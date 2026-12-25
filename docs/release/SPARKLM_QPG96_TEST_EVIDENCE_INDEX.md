# SparkLM QP-G96 — Test Evidence Index

**Date:** 2026-12-25 · **Branch:** `qp/g96-real-certification-release` (local) · **Base:** `2189221` (QP-G95)

**Evidence labels:** TESTED LOCALLY · MOCKED · LIVE JUDGE0 · GITHUB ACTIONS · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN

The raw outputs are kept outside the repository, in the lead's scratch area, and listed by name in §6. Nothing here ran against Neon or production.

## 1. Final full backend suites (the release tree)

| Run | Environment | Result | Label |
|---|---|---|---|
| PG 15, image `ankane/pgvector:latest` (CI's exact image) | Fresh Python 3.12.10 venv built only from `backend/requirements.txt` + `backend/requirements-ml.txt`, as CI does; final tree `79a1998` | **8,361 passed, 0 failed, 34 skipped, 4 xfailed**; exit 0; 47 min 10 s; 8,399 collected | TESTED LOCALLY |
| Exact PG 17.11 (production's version) | same venv, same tree | **8,362 passed, 0 failed, 33 skipped, 4 xfailed**; exit 0; 44 min 27 s; 8,399 collected | TESTED LOCALLY |

Between the tested tree and the commit only these changed: the three R3-01 tests in `common/test_qpg96_ci_gate.py` and the description text (`_about`) of `backend/pip-audit-exceptions.json`, both re-run on both servers (161 and 161 passed); one trailing blank line removed from `qpg96_sql/10_roles_and_grants.sql`, with the three test files that read the SQL package re-run on both servers (146 passed plus the PG 16+-only skip on PG 15; 147 passed on PG 17.11); and 5 documents that no test reads (`SPARKLM_QPG96_OWNER_ACTION_CHECKLIST.md`, `SPARKLM_QPG96_REAL_CERTIFICATION_AND_RELEASE_READINESS_REPORT.md`, `SPARKLM_QPG96_TEST_EVIDENCE_INDEX.md`, `F_review_gr208_round3.md`, `register_qpg96.md`). Earlier full runs on earlier trees, all with 0 failures:
- before the GR-208 review fixes: 8,289 passed on PG 15 and 8,290 on PG 17.11;
- after the round-1 review fixes: 8,327 and 8,328.

Each later run adds only the new gate tests.

Command, from `backend/LearnLM`: `[TEST_POSTGRES_PORT=5434] TEST_POSTGRES_DB=<db> python -m pytest -q -p no:cacheprovider --create-db -rfE`. The only warning in both runs is the pre-existing `google.generativeai` end-of-support FutureWarning (debt D29). Skips, reconciled exactly in the itemized pass (§3a):
- 27 opt-in migration probes;
- 4 Python-only wrapper-contract cases;
- 1 opt-in canary end-to-end test;
- 1 opt-in baseline generator;
- on PG 15 only, 1 PostgreSQL 16+-only test.

The 4 xfails are strict, documented blockers in `test_qpl1_serving_equivalence` (GR-90 ×2, GR-94 ×2).

**Superseded runs.** The runs on the owner's older venv were stopped at 27% with 0 failures once the dependency pins changed (GR-217), so they are not release evidence. The fresh venv differs from the owner's venv: the owner's venv had extra and older packages.

## 2. CI reproduced locally, job by job (GR-208)

| CI job / step | Local reproduction | Result | Label |
|---|---|---|---|
| backend: flake8 `--select=E9,F63,F7,F82` (whole backend) | fresh venv | 0 | TESTED LOCALLY |
| backend: `compileall` | fresh venv | OK | TESTED LOCALLY |
| backend: `manage.py export_languages --check` | fresh venv, CI environment variables, target verified local (no `.env` in worktree) | "up to date" | TESTED LOCALLY |
| backend: `pytest groups common` | covered by the full suites (§1, a superset) | see §1 | TESTED LOCALLY |
| dependency audit, **old pins**, CI's exact command | owner venv's pip-audit 2.10.1 | **70 advisory rows (66 unique advisories) in 5 packages, exit 1**: CI would have failed | TESTED LOCALLY |
| dependency audit, **new pins**, through `scripts/pip_audit_gate.py` | same | **"No known vulnerabilities found, 1 ignored", exit 0** | TESTED LOCALLY |
| frontend: `npm ci --legacy-peer-deps` | Node 24.15.0 (CI pins 24.x), full LF snapshot of the commit-to-be tree | OK | TESTED LOCALLY |
| frontend: typecheck | same | OK | TESTED LOCALLY |
| frontend: unit tests (Vitest) | same | **232 / 232 passed** | TESTED LOCALLY |
| frontend: build | same | OK | TESTED LOCALLY |
| frontend: production-config guard rejects a localhost API URL | same | guard fired (PASS) | TESTED LOCALLY |
| **The same jobs on GitHub Actions** | Run 51790162615: the owner-authorised push of `9ea2795` to `qp/g96-real-certification-release` | Every gated job **succeeded**: backend 16 min 46 s, audit 44 s, frontend 37 s, every step successful. Deployment smoke **skipped** (main-push only). Read from the public API; job logs need a login | **GITHUB ACTIONS** |
| **The same jobs on the evidence commit** | Run 51795156810: the owner-authorised push of `d841a0a` (documents only) | Every gated job **succeeded**: backend 23 min 23 s, audit 41 s, frontend 46 s, every step successful. Deployment smoke **skipped** (main-push only) | **GITHUB ACTIONS** |
| **The same jobs on the documentation commits** | Run 51799726068: the owner-authorised push of `48abf00` and `3cca57a` together (head `3cca57a`) | Every gated job **succeeded**: backend 24 min 18 s, audit 25 s, frontend 40 s, every step successful. Deployment smoke **skipped** | **GITHUB ACTIONS** |

The earlier "frontend unit tests not runnable in the worktree" (E-G96-03) is resolved. A clean snapshot with its own `npm ci` runs all 232. One earlier attempt exported only the frontend folder, and a cross-check test that reads the backend's `groups/urls.py` failed (231/232). That attempt is superseded and is not a code defect.

## 3. GR-208 / GR-217 remediation checks

| Check | Result | Label |
|---|---|---|
| New tests (`common/test_qpg96_ci_gate.py`, `groups/test_qpg96_pdf_extraction.py`) plus `common/test_ci_workflows.py` | 68 passed | TESTED LOCALLY |
| Deliberate breaks (CI trigger, gate rules, requirement floors, retired imports, ImageMath guard, PDF paths) | **22 / 22 caught**; every file restored byte-identical (sha256) | TESTED LOCALLY |
| The crafted PDF from the regression test | **PyPDF2 3.0.1: hangs** (the old code was exposed to a CPU-pinning upload). **pypdf 7.4.2: finishes.** Both read a normal PDF correctly | TESTED LOCALLY |
| Fresh venv `pip check` | No broken requirements; `orjson`, `langgraph`, `langchain` (umbrella) and `PyPDF2` absent; `meteorjson` 3.13.0 present | TESTED LOCALLY |
| meteorjson provenance | PyPI trusted publishing from `trailofbits/meteorjson` (attestation checked) | DOCUMENTED ONLY |
| Independent review of the remediation (Agent F), round 1 | **CONDITIONAL PASS**: 16 findings (0 Critical, 0 Major, 6 Minor, 6 Nit, 4 Info) | TESTED LOCALLY |
| Round-1 fixes (FR-01…FR-14) | 33/33 deliberate breaks caught, including the reviewer's 6 survivors (F01–F06); `common/` + PDF tests **806 passed** on PG 15 and PG 17.11 in the worktree; real gate run **PASS** (114 dependencies inspected) | TESTED LOCALLY |
| Round 2: re-verification (Agent F) | **CONDITIONAL PASS.** All twelve fixes confirmed; the lead's 33/33 reproduced; F's own mutants 16/24. New findings: Minor N-01 (the inspection failed open on output that proved nothing); Nits N-02 to N-05; Info N-06 to N-08 | TESTED LOCALLY |
| Round-2 fixes (N-01…N-08) | **158 passed** on PG 15 and PG 17.11 (gate tests 113, plus workflow, keepalive and PDF tests). **52/52** deliberate breaks caught; the first run caught 51/52, and the survivor (R08) exposed a test passing for the wrong reason, which was fixed. Real run of the hardened gate: **PASS** ("every exception verified (1); sunsets checked (1)") | TESTED LOCALLY |
| Round 3: verification of the round-2 fixes (Agent F) | **CONDITIONAL PASS. The only condition is a green GitHub Actions run on the pushed release commit (owner authorisation). A round-3 addendum confirmed the R3-01 and R3-02 fixes and accepted the R3-03 deferral.** Confirmed: P1–P5 now fail closed; the real pip-audit 2.10.1 output parses; the lead's 52/52 reproduces. F's own mutants: 27/34. S01–S03 are correct but untested behaviour; the other survivors are equivalent in practice or the accepted F09 | TESTED LOCALLY |
| Round-3 Nits (R3-01, R3-02) | Three tests pin S01–S03; **55/55** deliberate breaks caught. The exceptions file's description is updated. R3-03 is deferred to QP-G97. **161 passed** on PG 15 and **161 passed** on PG 17.11 (gate, workflow, keepalive and PDF tests; `test_qpg96_ci_gate.py` has 116 tests) | TESTED LOCALLY |

## 3a. Itemized validation (both servers, fresh venv)

These group runs come from earlier in QP-G96, before the last review rounds changed the gate tests. Every test in them is also inside the final full suites (§1).

| Group | PG 15 | PG 17.11 |
|---|---|---|
| Five-language pipeline (13 files) | 304 passed, 4 skipped, 0 failed | 304 passed, 4 skipped, 0 failed |
| Migrations and permissions (19 files) | 531 passed, 28 skipped, 0 failed | 532 passed, 27 skipped, 0 failed |
| Security and concurrency (17 files) | 304 passed, 1 skipped, 0 failed | 304 passed, 1 skipped, 0 failed |
| Every file with a skip or xfail source (24 files, `-rsx`) | 1,441 passed, 7 skipped, 4 xfailed | 1,442 passed, 6 skipped, 4 xfailed |

**Skip reconciliation.** The unique skipped tests across these groups are:

| Reason | Count |
|---|---|
| `test_g90_migration_probe`, opt-in (`SPARKLM_MIGRATION_PROBE=1`) | 21 |
| `test_g91_migration_probe`, opt-in | 6 |
| `test_qpg94_wrapper_invariant`: "v3 is defined for Python only" | 4 |
| `test_qpg95_canary_campaign`, opt-in end-to-end database | 1 |
| `test_qpl1_serving_equivalence`, opt-in baseline generation | 1 |
| **Total, PG 17.11** | **33** |
| `test_qpg96_identity_check`, PostgreSQL 16+ only (PG 15 only) | +1 → **34** |

These match the full suites exactly. The 4 xfails are `test_qpl1_serving_equivalence`: GR-90 ×2 and GR-94 ×2.

## 4. Earlier QP-G96 workstream evidence

| Workstream | Evidence | Label |
|---|---|---|
| Live Judge0 canary | Python, JavaScript, Java, C and C++ PASS; Oracle 24/24; gate PASS; 220 of 298 possibly billed; 0 key occurrences in evidence | LIVE JUDGE0 (local non-production DB) |
| Canary hardening (A, lead) | 45 passed, 1 skipped (`test_qpg96_canary_hardening.py`) | TESTED LOCALLY / MOCKED |
| Neon package (B) | 55 tests; local rehearsal on PG 17.11: 17 migrations, 50 triggers, verifier 6/6 then 20/20 | TESTED LOCALLY |
| Operator identity (C) | `test_qpg96_operator_multi_login.py` (9), `test_qpg96_identity_check.py`; identity SQL rehearsed locally | TESTED LOCALLY |
| Census hardening (D) | 17-file set: PG 17.11 993 passed; PG 15 992 passed, 1 skipped (PG 16+-only) | TESTED LOCALLY |
| Learner-data boundaries (L) | `test_qpg96_elo_runtime_independence.py` (17), `test_qpg96_elo_canonical_exclusion.py` (6) | TESTED LOCALLY |
| Pipeline (P) | `test_qpg96_pipeline_versions.py`, `test_qpg96_pipeline_lifecycle.py` (15), `test_qpg96_pipeline_leak_five.py` (5) | TESTED LOCALLY / MOCKED |
| Independent review, first round (F) | CONDITIONAL PASS; mutation 18/22 killed, then gaps fixed, 11/11 remediation mutants killed, P 5/6 (survivor equivalent); PG 17.11 subset 699 passed, 1 skipped | TESTED LOCALLY |
| Static checks on the diff | flake8 0; compileall OK; `git diff --check` 0; secret scan clean (only fake sentinels and placeholders) | TESTED LOCALLY |
| Preservation | Owner's 63 protected files 63/63 identical; 14 other worktrees unchanged (HEAD and clean status) | TESTED LOCALLY |

## 5. Not run (by design or awaiting authorisation)

- NEON BRANCH: no branch created (owner: prepare only).
- PRODUCTION: no migration, grant, census, cutover, reseed, reset, certification or deploy.
- The PR's own CI run: it needs the PR, which the owner opens, and it formally closes E-G96-03 (GR-225). CI on the release commit itself is green (§2).
- Frontend lint: 141 errors inherited from `main`. CI does not run lint.

## 6. Raw output files (lead's scratch area, not in the repository)

`ci/full_15.txt`, `ci/full_1711.txt`, `ci/pip_audit_ci_exact.txt`, `ci/gate_run.txt`, `ci/frontend_ci_full.txt`, `ci/frontend_ci.txt` (superseded partial export), `ci/venv312_build.txt`, `ci/flake8_ci.txt`, `ci/mutation_gr208.txt`, `ci/snapshot_tree.txt` (tree `ee2bb20`), `ci/repro_pypdf2_hang.py`.

After the review rounds:
- `rem/mutation_rem.txt` (33/33);
- `final/full2_15.txt` and `final/full2_1711.txt` (after round 1);
- `rem3/mutation_rem3.txt` (51/52) and `rem3/mutation_rem3b.txt` (52/52);
- `rem3/gate_real_run.txt`;
- `final/full3_15.txt`, `final/full3_1711.txt` and `final/full3_tested_tree.txt` (tree `79a1998`, the final suites);
- `final/final_checks_9ea2795.txt` (the final checks on the release commit);
- `final/gha_run_51790162615.json`, `final/gha_run_51790162615_steps.txt` and `final/gha_watch.txt` (the GitHub Actions run on the release commit);
- `final/gha_run_51795156810*` and `final/gha_run_51799726068*` (the runs on the evidence and documentation commits);
- `final/neon_lf_checksums.txt` (the Neon package checksums recomputed at `3cca57a`).
