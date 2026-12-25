# SparkLM — QP-G96 Real Certification and Release Readiness Report

**Date:** 2026-12-25
**Branch:** `qp/g96-real-certification-release` (base `2189221`, QP-G95; GitHub `main` = `b90f005`, untouched)
**Evidence labels:** TESTED LOCALLY · MOCKED · LIVE JUDGE0 · GITHUB ACTIONS · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN

## 1. Verdicts (kept separate)

| Area | Verdict | Evidence |
|---|---|---|
| **Engineering readiness** | **GO.** **GR-208 CLOSED:** GitHub Actions run 51790162615 passed on the pushed release commit `9ea2795`: backend tests, the dependency audit through the gate, and the frontend job. E-G96-03, now tracked as GR-225: **OPEN** until the release PR's own CI run passes; the frontend unit tests already passed in the push runs | GITHUB ACTIONS (§4) and TESTED LOCALLY: full suites on PG 15 (CI image) and exact PG 17.11, 0 failures (§2); frontend CI job reproduced (§3); audit gate (§4); mutation testing |
| **Independent review (Agent F)** | QP-G96 workstreams: **CONDITIONAL PASS** (no Critical or Major finding; every condition met). GR-208 fix, rounds 1–3: **CONDITIONAL PASS**. The only remaining condition is a green GitHub Actions run on the pushed release commit | §5 |
| **Real Judge0 certification** | **5/5 languages PASS for the canary question**, on a **local non-production** database. **Production certification: NOT RUN** | LIVE JUDGE0 (§7) |
| **Production database readiness** | **NO-GO.** Migrations to 0069, roles, grants, REVOKEs and identity SQL are prepared and rehearsed locally on PG 17.11. **NEON BRANCH: NOT RUN** | §12 |
| **Deployment readiness** | **NO-GO.** Open gates: the PR to `main` and its own CI run, the Neon rehearsal, owner decisions, and the manual-first migration. CI on the release commit is green (GR-208 closed) | §13, §14 |
| **Canonical serving readiness** | **NO-GO; OFF by design.** Needs D6, an activation decision and production certification | §8 |
| Legacy cutover / production census | **NOT PERFORMED** (plans prepared; census code hardened) | §12 |
| Question-bank coverage | **Insufficient**: 0 production canonical questions certified. Owner decision 2026-12-25 (planning): retire the old bank only after the fresh canonical bank is ready and eligible for serving; preserve historical records | §12 |
| Research readiness | **NOT VALIDATED.** Learner-data boundaries hardened (Elo); the event pipeline is QP-G97 | §9 |

## 2. Final full backend suites (release tree)

Both runs tested tree `79a1998`. It has every application, workflow, migration and requirements file exactly as committed. Between that tree and the commit only these changed: the three R3-01 tests in `common/test_qpg96_ci_gate.py` and the description text (`_about`) of `backend/pip-audit-exceptions.json`, both re-run on both servers (161 and 161 passed); one trailing blank line removed from `qpg96_sql/10_roles_and_grants.sql`, with the three test files that read the SQL package re-run on both servers (146 passed plus the PG 16+-only skip on PG 15; 147 passed on PG 17.11); and 5 documents that no test reads (`SPARKLM_QPG96_OWNER_ACTION_CHECKLIST.md`, `SPARKLM_QPG96_REAL_CERTIFICATION_AND_RELEASE_READINESS_REPORT.md`, `SPARKLM_QPG96_TEST_EVIDENCE_INDEX.md`, `F_review_gr208_round3.md`, `register_qpg96.md`). They used a **fresh Python 3.12.10 environment built only from `backend/requirements.txt` + `backend/requirements-ml.txt`**, the way CI builds it. The owner's development venv was not used: it had extra and older packages. Fresh test databases on each server; no network, no Neon, no production.

| | PG 15 | PG 17.11 (production's version) |
|---|---|---|
| Server | `ankane/pgvector:latest` (CI's exact image), port 5432 | `postgres:17.11`, port 5434 |
| Command (from `backend/LearnLM`) | `TEST_POSTGRES_DB=test_learnlm_g96_final3_15 python -m pytest -q -p no:cacheprovider --create-db -rfE` | `TEST_POSTGRES_PORT=5434 TEST_POSTGRES_DB=test_learnlm_g96_final3_1711 python -m pytest -q -p no:cacheprovider --create-db -rfE` |
| Collected | 8,399 | 8,399 |
| **Passed** | **8,361** | **8,362** |
| **Failed / errors** | **0 / 0** | **0 / 0** |
| Skipped | 34 | 33 |
| Expected failures (xfail) | 4 | 4 |
| Exit code | 0 | 0 |
| Duration (both servers ran at the same time) | 47 min 10 s | 44 min 27 s |
| Warnings | 1: `google.generativeai` end-of-support FutureWarning (pre-existing, debt D29) | same |

**Earlier full runs, all with 0 failures,** in the same fresh environment:
- Before the GR-208 review fixes: 8,289 passed on PG 15 and 8,290 on PG 17.11.
- After the round-1 review fixes, before N-01: 8,327 on PG 15 and 8,328 on PG 17.11.

Each later run adds only the new gate tests.

**Why tests skip (reconciled exactly; §6).** The 33 skips on PG 17.11 are all opt-in or by design:
- 21 + 6 migration probes (opt-in, `SPARKLM_MIGRATION_PROBE=1`). Migrations 0055–0069 were instead rehearsed locally and verified independently (§12).
- 4 parametrised cases of the wrapper contract v3, which is defined for Python only.
- 1 opt-in canary end-to-end test (`QPG95_CANARY_E2E_DB`).
- 1 opt-in baseline generator (`SPARKLM_QPL1_WRITE_BASELINE=1`).

PG 15's 34th skip is the PostgreSQL 16+-only identity test (`GRANT … WITH INHERIT/SET`). The 4 xfails are strict, documented known blockers in `test_qpl1_serving_equivalence`: GR-90 (C/C++ signature contract) ×2 and GR-94 (unknown contract version) ×2. No skip is caused by a missing toolchain.

**Superseded runs.** Two runs on the owner's venv with the old pins were stopped at 27% with 0 failures, because the dependency set changed (GR-217). They are not release evidence.

## 3. Frontend (the release frontend)

The frontend tested is the release's own. A full LF snapshot of the commit-to-be tree, including the backend files one test cross-checks, was exported from git and installed with its own `npm ci`. No other checkout and no shared `node_modules` were used. The release's frontend tree (`studysphere-ai-11`, git tree `12397df3d964`) is byte-identical to `main`'s, and that exact tree was installed and tested.

| CI step | Result | Label |
|---|---|---|
| `npm ci --legacy-peer-deps` (Node 24.15.0; CI pins 24.x) | OK | TESTED LOCALLY |
| Typecheck (`tsc --noEmit -p tsconfig.app.json`) | PASS | TESTED LOCALLY |
| Unit tests (Vitest) | **232 / 232 passed** (13 files) | TESTED LOCALLY |
| Production build | PASS | TESTED LOCALLY |
| Production-config guard (localhost API URL rejected) | PASS (guard fired) | TESTED LOCALLY |
| The same on GitHub Actions | **PASS** in run 51790162615 (push of `9ea2795`): the install, typecheck, Vitest unit-test, build and production-guard steps all succeeded | GITHUB ACTIONS |
| Lint | 141 errors, inherited from `main`; CI does not run lint | TESTED LOCALLY |

Frontend files changed against `main`: **0**. **The frontend unit tests passed in CI on the release commit** (run 51790162615). As the owner specified, E-G96-03 (tracked as GR-225) formally closes only when the release PR's own CI run passes; that run starts when the owner opens the PR.

## 4. GR-208: CI and dependency security

**What was wrong**, found by reproducing every CI job locally:
1. CI ran only on PRs to `main` and pushes to `main`. QP-G94 and QP-G95 were pushed as feature branches with no PR, so **CI never ran on either release candidate.**
2. The dependency audit's two exceptions carried "EXPIRES: 2026-10-01" in a YAML comment. Nothing enforced the date.
3. Audited exactly as CI runs it, the pinned requirements carried **70 advisory rows (66 unique advisories) in 5 packages**, so **the first PR would have failed CI.**
4. One advisory was exploitable here. **A crafted PDF hangs PyPDF2 3.0.1 (reproduced).** One upload to `api/upload-pdf/` could pin SparkLM's single 0.1 vCPU instance. Neither PDF path had a test.

**What was fixed** (first round, then hardened after the independent review, §5):
- **Every branch runs CI.** `ci.yml` runs on every pushed branch except `backup/**` snapshots, plus `workflow_dispatch`. The first fix covered `qp/**` only; the review found release branches named `qp1-…`, `qp-…` and `rc/…` in this repository's history. The production smoke test stays **main-push only**, and the workflow token is read-only (`contents: read`).
- **The exceptions are enforced, not commented.** They moved to `backend/pip-audit-exceptions.json`. CI audits through `scripts/pip_audit_gate.py`:
  - It refuses to audit if any entry is expired, undocumented, dated in the future or longer than 120 days. It has no date-override flag.
  - After a clean audit it inspects the same requirements again (`--strict`, JSON with aliases, no ignores). It fails when an exception's **premise** is false (a `no-fixed-release` advisory gets a fix, or a `fix-deferred` one has none), and when an exception's advisory is no longer reported for its package.
  - It fails when a listed **sunset** has passed while the package is still resolved.
  - It **fails closed** when the inspection proves nothing: no JSON, an empty dependency list, a package pip-audit could not audit, or a layout it does not recognise (review round 2, N-01). For that reason both workflows pin pip-audit 2.10.1.
  - A refused file still shows the audit's findings.
- **A weekly scheduled audit** (`dependency-audit.yml`) runs the same gate, so a date passing on a quiet repository is reported.
- **Structural tests pin all of this.** No `if:` or `continue-on-error` on the gated jobs, no `paths` filters, and the gate audits exactly the file Render installs.
- Dependencies (GR-217):

| Package | Before → after | Advisories cleared |
|---|---|---|
| Django | 5.2.17 → **5.2.20** (5.2 LTS patch line) | 15 |
| djangorestframework | 3.17.2 → **3.18.3** (breaking changes do not apply: every many=True use is output-only) | 3 |
| Pillow | 12.3.0 → **13.0.0** | 42 (+1 with no fix: see the exception below) |
| langchain (umbrella) | 1.2.17 → **removed**; it was never imported, and removing it drops langgraph and langgraph-sdk | 1 (+ expired PYSEC-2026-2192) |
| orjson | 3.13.0 → **removed from the tree**: `langsmith>=0.16.12` uses `meteorjson`, Trail of Bits' maintained fork (provenance checked) | 4 distinct (no fixed orjson release exists) |
| PyPDF2 → pypdf | 3.0.1 → **pypdf 7.4.2** (same API) | expired PYSEC-2026-1835 |

**Dependency result:** **0 unexcepted advisories** ("No known vulnerabilities found, 1 ignored", exit 0). The **one documented exception** is CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9), Pillow `ImageMath` divide/modulo:
- no fixed Pillow release exists;
- SparkLM never calls `ImageMath`, and `test_backend_never_uses_pil_imagemath` fails if it ever does;
- the exception **expires 2027-03-31**.

**Dated follow-ups (GR-218, now enforced by the gate):**
- **2027-03-31:** the Pillow exception expires. It also fails earlier if Pillow publishes a fix.
- **2027-05-31:** the `meteorjson` sunset. The gate fails after it while meteorjson is still resolved. The preferred fix is to replace the LangChain splitter and drop 17 distributions.
- **Recorded:** a hashed lock file (GR-219), PDF upload caps (GR-220), SHA-pinned actions (GR-221), required checks on `main` and Render's deploy trigger (GR-222, owner), and the ML requirements' audit scope (GR-223).

**Verification:**

| Check | Result |
|---|---|
| New tests, round 1 | 68 passed; 22/22 deliberate breaks caught |
| After the round-1 review fixes (`common/` + PDF tests, in the worktree) | **806 passed** on PG 15 and on PG 17.11. **33/33** deliberate breaks caught, including all 6 of the reviewer's surviving mutants |
| After the round-2 and round-3 review fixes (gate, workflow, keepalive and PDF tests, in the worktree) | **161 passed** on PG 15 and **161 passed** on PG 17.11 (gate, workflow, keepalive and PDF tests; `test_qpg96_ci_gate.py` has 116 tests) |
| Deliberate breaks after the round-2 and round-3 review fixes | **55/55 caught**, every file restored byte-identical:<br>- the 33 earlier ones, re-anchored;<br>- 7 of the reviewer's 8 round-2 survivors (the eighth, an ImageMath import built at run time, is accepted);<br>- 12 new N-01/N-08 mutants;<br>- the reviewer's 3 round-3 survivors (S01–S03).<br>A first run caught 51/52. The survivor, R08, showed a test that could pass for the wrong reason; that test was fixed |
| Real gate run, hardened gate | Decision: "No known vulnerabilities found, 1 ignored". Strict inspection: 114 dependencies; "every exception verified (1); sunsets checked (1)". **PASS**, exit 0 |
| Crafted PDF | PyPDF2 3.0.1 hangs; pypdf 7.4.2 finishes |
| Render build | Python 3.12.7; every new pin supports it |
| **GitHub Actions on the release commit** | **PASS.** Run [51790162615](https://github.com/Kurapati-Sai-Suhas/SparkLM/actions/runs/51790162615): owner-authorised push of `qp/g96-real-certification-release`, head `9ea2795`, 2026-12-25 13:10–13:27 UTC.<br>- Backend tests (pytest + Postgres): success, 16 min 46 s; flake8, compileall and the language registry passed too.<br>- Dependency audit through the gate: success, 44 s.<br>- Frontend (typecheck, Vitest, build, guard): success, 37 s.<br>- Deployment smoke: **skipped** (main-push only, as required).<br>Read from the public GitHub API. Job logs need a GitHub login and were not read |
| **GitHub Actions on the evidence commit** | **PASS.** Run [51795156810](https://github.com/Kurapati-Sai-Suhas/SparkLM/actions/runs/51795156810): owner-authorised push of `d841a0a` (documents only), 2026-12-25 13:51–14:14 UTC. Backend tests: success, 23 min 23 s. Dependency audit: success, 41 s. Frontend, including Vitest: success, 46 s. Every step succeeded; deployment smoke skipped (main-push only) |
| **GitHub Actions on the documentation commits** | **PASS.** Run [51799726068](https://github.com/Kurapati-Sai-Suhas/SparkLM/actions/runs/51799726068): owner-authorised push of `48abf00` and `3cca57a` together (head `3cca57a`, documents only), 2026-12-25 14:28–14:52 UTC. Backend tests: success, 24 min 18 s. Dependency audit: success, 25 s. Frontend: success, 40 s. Every step succeeded; deployment smoke skipped |

**GR-208 status: CLOSED (2026-12-25).** CI ran on the pushed release commit, and every gated job passed (run 51790162615). The production smoke test was skipped: it stays main-push only. This run was also review round 3's only condition. Each job carries one platform annotation: `actions/checkout@v4`, `setup-python@v5` and `setup-node@v4` target the deprecated Node.js 20 runtime and are forced to run on Node 24. This is not a failure; it is recorded under GR-221.

## 5. Independent review (Agent F)

**First round (QP-G96 workstreams): CONDITIONAL PASS.**
- No Critical or Major finding.
- Every Minor finding was fixed and verified twice: each reproduction test fails as intended, and each deliberate break is caught.
- F rehearsed the whole Neon package on exact PG 17.11: 0054 → 0069, verifier 6/6 and 20/20, identity scripts.
- Mutation: 18/22 killed at first; the gaps were fixed, then 11/11 remediation mutants were killed.
- Its conditions were met: green final suites, the register additions (GR-214, GR-215, GR-216, GR-206 annotated), and the evidence labels kept.

**GR-208 review, round 1: CONDITIONAL PASS.**
- **Findings:** 16 in total (0 Critical, 0 Major, 6 Minor, 6 Nit, 4 Info). No way was found for the gate to exit 0 while an advisory is unignored.
- **Independently confirmed:**
  - the dependency changes are behaviour-safe for SparkLM's call sites;
  - 17 PDFs × 3 upload modes give the same results under pypdf, apart from two improvements: the crafted PDF no longer hangs, and AES-encrypted PDFs with an empty password now open;
  - the crafted PDF hangs PyPDF2 for more than 15 s and takes 0.03 s in pypdf;
  - no import path to the removed packages remains;
  - the reviewer's own OSV check of the 115-distribution closure found only the excepted advisory.
- **Conditions:**
  1. GitHub Actions green on the pushed commit;
  2. FR-01, the structural CI tests;
  3. the wording fixes FR-07, FR-08 and FR-09.
- **Lead remediation:** conditions 2 and 3 done. Also fixed: FR-02, FR-03 (enforced sunset), FR-05, FR-06, FR-10, FR-11, FR-12 and FR-14 (permissions). Recorded with owners and dates: FR-04 → GR-219, FR-13 → GR-220, FR-14 remainder → GR-221, FR-15 → GR-222, FR-16 → GR-223.

**GR-208 review, round 2 (re-verification of round 1): CONDITIONAL PASS.**
- **Confirmed:** all twelve claimed fixes hold. The four "recorded, not fixed" items are worded accurately. The lead's 33/33 deliberate breaks reproduce on F's own copy.
- **F's own new mutants:** 16 of 24 killed.
- **New Minor finding, N-01:** the gate's JSON inspection failed open on output it could read but that proved nothing: a skipped package, an empty list, renamed keys or a missing advisory. The premise and sunset checks could pass without checking anything. The main pip-audit decision was unaffected.
- **Smaller findings:** Nits N-02 to N-05 and Info N-06 to N-08.
- **Conditions:**
  1. GitHub Actions green on the pushed release commit;
  2. N-01 fixed with tests, or the limitation recorded.
- **Lead remediation:**
  - **N-01 fixed.** The inspection runs with `--strict` and `--aliases on`. It accepts only a non-empty list in which every package was audited and every advisory has its fields. Each exception must be reported for its own package. The premise is checked both ways. pip-audit is pinned to 2.10.1, and a test ties both workflows to the gate.
  - **N-02:** tests now kill R03, R04, R07, R08, R13 and F07/R12. F09, an ImageMath import built at run time, is accepted as a limit of a text-based guard.
  - **N-03:** checklist B3 names the exact check names.
  - **N-04, N-05, N-07:** docstring and wording.
  - **N-08:** the CI audit job has a 20-minute limit.
  - **N-06 accepted:** PyYAML and packaging are installed in production anyway (langchain-core requires both), so the exact pins add determinism, not a package.

**GR-208 review, round 3 (verification of the round-2 fixes): CONDITIONAL PASS. The only condition is a green GitHub Actions run on the pushed release commit (owner authorisation). A round-3 addendum confirmed the R3-01 and R3-02 fixes and accepted the R3-03 deferral.**
- **Confirmed:**
  - every fail-open probe (P1–P5) now exits 4;
  - the real pip-audit 2.10.1 output still parses;
  - the lead's 52/52 reproduces on F's copy;
  - N-02 to N-08 are fixed, or accepted with sound reasoning.
- **No new defect above Nit.** F's own mutants: 27 of 34 killed. Three of the survivors (S01–S03) are correct behaviour that no test pinned; the rest are equivalent in practice, or the accepted F09.
- **Lead remediation:**
  - **R3-01:** three tests now pin S01–S03; mutation **55/55**.
  - **R3-02:** the exceptions file's description now covers the second inspection.
  - **R3-03 deferred to QP-G97:** logging the running pip-audit version. CI's install step already logs it, and changing the gate's code right before its first real CI run is not worth the risk.
  - **R3-04:** the documents are completed.

## 6. Itemized validation

Groups re-run separately, with per-test reasons, on both servers. These runs come from earlier in QP-G96, before the last review rounds changed the gate tests. Every test in them is also inside the final full suites in §2.

| Group | PG 15 | PG 17.11 |
|---|---|---|
| Five-language pipeline (13 files) | 304 passed, 4 skipped, **0 failed** | 304 passed, 4 skipped, **0 failed** |
| Migrations and permissions (19 files, including reverse guards, grants, writer gates, Neon package, identity) | 531 passed, 28 skipped, **0 failed** | 532 passed, 27 skipped, **0 failed** |
| Security and concurrency (17 files, including the GR-154 and GR-182 races, census hardening, canary hardening, ledger, Elo boundaries, CI gate, PDF) | 304 passed, 1 skipped, **0 failed** | 304 passed, 1 skipped, **0 failed** |
| Every file with a skip or xfail source (24 files, run with `-rsx`) | 1,441 passed, 7 skipped, 4 xfailed | 1,442 passed, 6 skipped, 4 xfailed |

The skip reasons reconcile exactly with the full suites' 33 (PG 17.11) and 34 (PG 15) skips; see §2 and `SPARKLM_QPG96_TEST_EVIDENCE_INDEX.md` §3a.

## 7. Real Judge0 evidence (kept strictly separate)

| Kind | When | What | Label |
|---|---|---|---|
| Connectivity smoke test | 2026-12-11 | 5 tiny submissions Accepted | LIVE JUDGE0 (not certification) |
| Metadata check | 2026-12-19 16:43 IST | 7 GETs. Judge0 1.14.0; all 5 runtimes match policy; 5.0 s / 256000 KB accepted against the reported maxima. **GO** | LIVE JUDGE0 |
| Canary certification | 2026-12-19 and 2026-12-24 | Python, JavaScript, Java and C++ PASS (36 each). C PASS: 20 sent Dec 19, then on Dec 24 a resume re-polled 1 token (unbilled) and sent 16 more | LIVE JUDGE0, local non-production database |
| Oracle (Python) | 2026-12-24 | 24/24 SUCCESS | LIVE JUDGE0 |
| Quality gate | 2026-12-24 | PASS (all reviewed mutants killed) | LIVE JUDGE0 |
| **Spend** | | **Exactly 220** possibly-billed submissions (≈ $0.37) of the 298 ceiling. 0 pending, 0 unknown | ledger |
| Key handling | | Key read only by the hidden loader. Evidence scan: 0 key occurrences | TESTED LOCALLY |
| **Production certification** | | **NOT RUN.** Needs the deploy, `learnlm_certify_rw` and per-person logins | NOT RUN |

**Attribution note (GR-211).** The Dec 19 steps ran through the guarded canary script, labelled LIVE, after the owner's "Authorise both" answer and within every cap. The actor cannot be attributed from the logs. The lead completed the campaign on Dec 24, after the owner re-confirmed.

## 8. Five-language pipeline matrix

Full detail: `SPARKLM_QPG96_FIVE_LANGUAGE_PIPELINE_MATRIX.md`.

| Stage | Python | JavaScript | Java | C | C++ |
|---|---|---|---|---|---|
| Authoring, references, wrappers | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY |
| Execution and grading parity | MOCKED | MOCKED | MOCKED | MOCKED | MOCKED |
| Certification | MOCKED + **LIVE JUDGE0 PASS** (3.11.2) | MOCKED + **LIVE JUDGE0 PASS** (Node 12.14.0) | MOCKED + **LIVE JUDGE0 PASS** (OpenJDK 13.0.1) | MOCKED + **LIVE JUDGE0 PASS** (GCC 9.2.0) | MOCKED + **LIVE JUDGE0 PASS** (G++ 9.2.0) |
| Oracle / quality gate | MOCKED + **LIVE JUDGE0** (24/24; gate PASS) | MOCKED | MOCKED | MOCKED | MOCKED |
| Approval → activation → eligibility → serving | MOCKED (refusal paths too) | MOCKED | MOCKED | MOCKED | MOCKED |
| Hidden material never reaches learners | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY |
| Live approval / activation / serving | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| **Production certification** | **NOT RUN** | **NOT RUN** | **NOT RUN** | **NOT RUN** | **NOT RUN** |

## 9. What QP-G96 changed (by workstream)

| Agent | Change | Tests |
|---|---|---|
| A, plus lead | Canary hardening: target, limit and language-id pinning; INCOMPLETE classification; a separate two-key `metadata` subcommand; NO-GO wording (F-01); result-mode pin (F-02); CENSUS_USER blanking | `test_qpg96_canary_hardening.py` |
| B | Neon rehearsal package: plan; SQL 00/05/10/20/30/40; read-only verifier; migration driver (F-05 connection safety) | `test_qpg96_neon_package.py` (55) |
| C | Migration 0069 (several active personal logins per staff account; append-only identity trigger); production identity SQL; identity check script | `test_qpg96_operator_multi_login.py`, `test_qpg96_identity_check.py` |
| D | Census hardening (alias, snapshot, write/membership/attribute checks, session login, ledger refusal, pre-0055 refusal); reseed decision; cutover plan; reset plan (retire, never delete) | `test_qpg96_census_hardening.py` |
| E | Release audit: integration path, deploy triggers, gate checklist, security re-audit | — |
| L | Elo independent of runtime and memory (GR-190); canonical submissions move no learner model (GR-192) | `test_qpg96_elo_*` |
| P | GR-182 trust re-check under lock; GR-199 `--operator` always; GR-200 Oracle version read; five-language lifecycle tests and matrix | `test_qpg96_pipeline_*` |
| Lead (GR-208 / GR-217) | CI trigger, expiry-enforcing audit gate, dependency upgrades, PyPDF2 → pypdf, first PDF-path tests, runbook rewrite | `test_qpg96_ci_gate.py`, `test_qpg96_pdf_extraction.py` |
| F | Independent adversarial review, two rounds, with mutation testing | `test_qpg96_pipeline_leak_five.py` (adopted) |

## 10. Findings

The full register is `register_qpg96.md`: GR-01..200 preserved; QP-G96 additions GR-201..225.

| ID | Severity | Finding | Final status |
|---|---|---|---|
| GR-201 | Minor | Canary target, limits and ids not pinned | RESOLVED |
| GR-202 | Minor | Canary classification and metadata reporting | RESOLVED |
| GR-203 | Major | One login per staff account blocked identity switch-on | RESOLVED (0069); owner review |
| GR-204 | Medium | Neon ADMIN option, `-c role=`, passwords, reviewer second login | Documented; owner steps |
| GR-205 | Minor | Census gaps (D96-01..09, F-03/04/07/13) | RESOLVED; census NOT PERFORMED |
| GR-206 | Minor | XAI radar still shows runtime-derived scores | Open (QP-G97, owner) |
| GR-207 | Minor | Default privileges expose new tables to the census role | Part B REVOKEs prepared (owner) |
| **GR-208** | **Major** | **CI never ran on the release commits** | **CLOSED:** GitHub Actions run 51790162615 green on the release commit `9ea2795` (three review rounds) |
| GR-209 | Minor | Merge timing, `/healthz` without a build id, partial migration, WIP commits, runbook | Handled; build id open |
| GR-210 | Minor | Production census JSON tracked in the public repo | Owner decision |
| GR-211 | Minor | Dec 19 live-run actor not attributable | Recorded |
| GR-212 | Major | A literal delete would destroy learner submissions | Resolved by design (retire); not authorised |
| GR-213 | Nit | Canary import fallback, PUBLIC SECURITY DEFINER helpers, Elo message text | Open, low risk |
| GR-214 | Minor | Census refuses if its role has any membership (F-16) | Preflight SQL prepared |
| GR-215 | Info | Promotion need not target the latest version (P-02) | By design |
| GR-216 | Nit | Test allow-list, untested blanking, docstring | Open, low risk |
| **GR-217** | **Major** | **70 dependency advisories; expired exceptions; PyPDF2 hang** | **RESOLVED LOCALLY** (§4) |
| GR-218 | Minor | Dated dependency follow-ups (2027-03-31, 2027-05-31) | **Enforced by the gate**; actions due before the dates |
| GR-219 | Minor | Production installs not reproducible (no lock file) | Open (QP-G97; owner) |
| GR-220 | Minor | `upload-pdf/` has no size, page or time cap (pre-existing) | Open (QP-G97; learner-facing) |
| GR-221 | Info | Actions pinned by tag; no concurrency group; checkout@v4, setup-python@v5 and setup-node@v4 target the deprecated Node.js 20 runtime | Permissions fixed; SHA pinning and action upgrades open (QP-G97) |
| GR-222 | Info | Required checks on `main` and Render's deploy trigger are outside the repo | **Owner action** |
| GR-223 | Info | `requirements-ml.txt` not audited (not production) | Recorded scope decision |
| GR-224 | Medium | On `main`, the warm-keeper, maintenance and bank-validation schedules have been disabled since 2026-12-01; maintenance and validation failed for a month before that (pre-existing) | **Owner action** |
| GR-225 | Minor | E-G96-03, split from GR-208: the frontend unit tests on the actual release PR | **OPEN** until the PR's own CI run passes |
| GR-182, 188, 190, 192, 199, 200 | — | QP-G95 carry-overs | RESOLVED or VERIFIED in QP-G96 |
| GR-155, 156, 159, 160, 195 | — | QP-G95 protections | Re-verified (review and full suites) |

## 11. Answers to the owner's questions

1. **Is the question pipeline operational?**
   - Locally, end to end in all five languages (MOCKED Judge0).
   - Certification on the real Judge0 for one canary question (LIVE JUDGE0).
   - Not in production.
2. **Which languages are certified on real Judge0?** Python, JavaScript, Java, C and C++, all PASS. This covers the canary question only, on the local non-production database `learnlm_g95_canary`.
3. **Which question versions are eligible in production?** None.
4. **Is the production database ready?** No. Prepared and rehearsed locally only.
5. **Was a production reseed required?** No. The reset strategy is to **retire, never delete**. It has been rehearsed locally and is not authorised.
6. **Was the historical census completed?** No: **NOT PERFORMED.** The code is hardened.
7. **Was legacy cutover completed?** No. The plan is prepared.
8. **Is operator identity active?** No. 0069 and the production SQL are prepared. Neon's direct endpoint is unverified.
9. **Canonical serving?** Intentionally OFF.
10. **Is the release on GitHub `main`?** No. `main` is `b90f005`, untouched. QP-G96 status: §16.
11. **Did Render deploy?** No.
12. **Did production migrations run?** No.
13. **Are learner submissions preserved?** Yes. Nothing in production was touched, and the reset plan preserves them by design.
14. **Owner actions:** §15 and `SPARKLM_QPG96_OWNER_ACTION_CHECKLIST.md`.
15. **Remaining risks:** §13.
16. **Next milestone:** §17.

## 12. Database package, Neon rehearsal, reseed and reset readiness

| Item | Location | Status |
|---|---|---|
| Neon rehearsal plan, SQL, verifier, driver | `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`, `qpg96_sql/`, `scripts/qpg96_neon_verify.py` | Rehearsed locally on PG 17.11: 0054 → 0069, inventory 17/50/21, verifier 6/6 then 20/20. **NEON BRANCH: NOT RUN** (`SPARKLM_QPG96_NEON_REHEARSAL_REPORT.md`) |
| Reseed decision | `SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md` | **No production reseed** |
| Question-bank reset (owner strategy) | `SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md` | Retire, never delete; users, submissions, progress and audit history retained. Rehearsed locally with learner rows identical before and after. **NOT AUTHORISED** for execution. Owner planning decision 2026-12-25: R1–R4 accepted, with the fresh bank first |
| Fresh question bank | through the full chain (version → Oracle → gate → review → educational review → third-person approval → certification → activation → D6) | Not started; QP-G97 |
| Reset reconciliation with the owner's Option A | `SPARKLM_QPG96_QUESTION_BANK_RESET_RECONCILIATION.md` | "Reseed not required" means no bulk rewrite of the old bank; a fresh canonical bank **is** still required. "Clear" is implemented as retirement. **Owner decision 2026-12-25: "Retire + fresh bank first"** (D-A1..D-A5 accepted; D-A6 coverage open). A planning decision only |
| Production-readiness roadmap | `SPARKLM_QPG96_PRODUCTION_READINESS_ROADMAP.md` | Ordered phases P1–P9 with dependencies; Judge0 evidence classes kept separate |

## 13. Remaining production blockers

- The PR to `main` and its own CI run, which formally closes E-G96-03 (GR-225); the owner opens it. CI on the release commit is green (GR-208 closed).
- Neon behaviour unverified: `-c role=` on the direct endpoint; ADMIN option on the service roles; the real legacy grants.
- Production role memberships of the census role (GR-214).
- Lock waits on the submissions table during 0056/0057. Mitigated by the manual-first migration with `lock_timeout` (B-4).
- Learner-visible change: Elo gains ignore runtime (GR-190); existing ratings are not recomputed.
- Reset ordering against D6: learners need a servable new bank before the old one is retired.
- Dated dependency follow-ups (GR-218, enforced by the gate).
- Whether CI actually blocks anything depends on `main`'s required checks and Render's deploy trigger (GR-222, owner).
- Production operations, pre-existing (GR-224):
  - since 2026-12-01, GitHub has disabled the warm-keeper, the daily maintenance sweep and the question-bank validation for inactivity;
  - before that, maintenance and validation failed on every run for a month.

## 14. Deployment sequence and rollback

From `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md` (current QP-G96 version). **Every step needs its own owner approval.**
1. Push the branch; PR to `main`; CI green on every job.
2. Render environment checks.
3. Neon PITR point.
4. Read-only preflights `00_…` and `05_…`.
5. Migrate manually to `0069` with the reviewed driver, in a quiet window.
6. Run `10_roles_and_grants.sql`, then immediately `20_census_revokes.sql`.
7. Run `30_…` and the verifier.
8. **Only then** merge with a merge commit. Render's `migrate` is then a no-op.
9. Post-deploy checks, including a PDF-upload smoke test.

**Rollback:** PITR restore or Render rollback, then a revert PR. Never migrate backwards.

## 15. Owner actions still required

See `SPARKLM_QPG96_OWNER_ACTION_CHECKLIST.md`. In order:
1. ~~Authorise the push of the QP-G96 branch~~: **done** 2026-12-25; CI green (run 51790162615). The documents-only evidence commit `d841a0a` was pushed with the owner's authorisation the same day (CI run 51795156810 green on it). The documentation commits `48abf00` and `3cca57a` (the reset reconciliation, the roadmap, GR-225 and the owner's bank decision) followed in one push (CI run 51799726068 green). Next: **open the PR to `main` (no merge)** with the prepared title and description. Its own CI run formally closes E-G96-03 (GR-225).
2. Gemini: confirm the old key is deleted and Render holds the new key (rotation done 2026-12-12; no new rotation).
3. Accept migration 0069 and its trigger.
4. Decide B-1 (Part B REVOKEs), B-2, B-4 and GR-210.
5. Name the three reviewers and their logins.
6. Neon branch rehearsal.
7. Production steps in the runbook's order.
8. First production certification.
9. Question-bank strategy: **decided 2026-12-25** (retire after the fresh bank is servable; D-A1..D-A5 accepted). Still to set: D-A6, the minimum fresh-bank coverage. Then D6. The full ordered plan is `SPARKLM_QPG96_PRODUCTION_READINESS_ROADMAP.md`.
10. Independent of this release: fix the failing maintenance and validation runs, then re-enable the three disabled schedules (GR-224).

## 16. Commits and GitHub state

| Item | Value |
|---|---|
| QP-G96 release commit | `9ea2795` (`9ea279574a938eaf255790c2262952a49900ff9b`); tested by GitHub Actions run 51790162615 |
| QP-G96 on GitHub | `9ea2795` on `qp/g96-real-certification-release`, pushed 2026-12-25 with the owner's authorisation (no force) |
| Evidence commit | `d841a0a` (documents only, on top of `9ea2795`), pushed 2026-12-25 with the owner's authorisation; CI run 51795156810 green on it |
| Documentation commits | `48abf00` (reset reconciliation, readiness roadmap, GR-225 split) and `3cca57a` (the owner's question-bank decision), documents only, pushed together on 2026-12-25 with the owner's authorisation; CI run 51799726068 green |
| Final evidence commit | The commit that contains this version of the report. It adds the CI evidence of that push, the Neon plan's corrected checksums and the Neon package index. Local until the owner authorises its push |
| `main` | `b90f005`, unchanged (verified live, read-only `git ls-remote`) |
| `qp/g95-production-path-closure` | `2189221` |
| `qp/g94-activation-certification-readiness` | `53f1c6f` |
| `backup/qp-g95-wip-2026-12-19` | `ada504f` |

Three owner-authorised fast-forward pushes of the feature branch: `9ea2795`; `d841a0a`; then `48abf00` with `3cca57a`. No force push, no history rewrite, no merge, no deploy, and `main` untouched (`b90f005`, verified with `git ls-remote` after each push). Vercel's GitHub integration built **preview** deployments of the frontend for the pushed commits, as it does for every branch push; there was no production deployment.

## 17. Next milestone (QP-G97)

1. The owner-authorised production path (§14) and the first production certification.
2. A new canonical question bank through the full three-person chain.
3. The D6 decision, then the reset.
4. Dependency follow-ups (GR-218) and a lock file.
5. The adaptive-learning track per the QP-G95 proposal, starting with the learner-event pipeline. No learner-facing Transformer.
