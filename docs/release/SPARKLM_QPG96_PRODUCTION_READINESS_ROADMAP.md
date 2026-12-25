# SparkLM QP-G96: production-readiness roadmap

**Date:** 2026-12-25. **Status:** plan. Each external step needs its own owner authorisation. Nothing below is marked done without evidence.

**Release state:**
- release commit `9ea2795`, evidence commit `d841a0a` and documentation commits `48abf00` and `3cca57a` are on `qp/g96-real-certification-release`;
- `main` = `b90f005`, untouched;
- GitHub Actions runs were green on every pushed tip: 51790162615 on `9ea2795` (GR-208 closed), 51795156810 on `d841a0a` and 51799726068 on `3cca57a`.

**Verdicts (kept separate):**

| Area | Verdict |
|---|---|
| Engineering readiness | **GO** |
| Production database readiness | **NO-GO** |
| Deployment readiness | **NO-GO** |
| Real production certification | **NOT RUN** |
| Canonical serving readiness | **NO-GO; OFF until D6** |

## 1. Dependency order

Arrows show "must come before". **[AUTH]** marks an owner authorisation for that step alone. **[OWNER]** marks owner work outside the repository.

```
P1 Repository and CI governance (independent of the database)
   1.1 Open PR to main (no merge)  ->  its own CI run  ->  closes E-G96-03 (GR-225)
   1.2 Required checks on main, exact names (GR-222) [OWNER]
   1.3 Render deploys only after checks pass (GR-222) [OWNER]
   1.4 Fix maintenance + bank validation, then re-enable the 3 schedules (GR-224) [OWNER]
   1.5 Gemini: confirm old key deleted and Render holds the new key (verification only) [OWNER]

P2 Owner decisions (before any production database work)
   2.1 Accept migration 0069 + append-only identity trigger (GR-203)
   2.2 Decide B-1 (Part B REVOKEs), B-2, B-4 (manual-first migration with lock_timeout), GR-210
   2.3 Name three distinct staff identities: technical reviewer, educational reviewer, approver
   2.4 Question-bank strategy: DECIDED 2026-12-25, retire + fresh bank first (D-A1..D-A5); D-A6 open

P3 Neon branch rehearsal [AUTH]          (needs P2.1, P2.2)
   3.1 Branch of production; direct endpoint; check -c role= and ADMIN option (GR-204)
   3.2 Plan §6: preflight 00/05 -> migrate to 0069 with the driver -> 10 grants -> 20 REVOKEs
       -> 30 validation -> verifier; census role memberships (GR-214)
   3.3 Identity SQL with per-person logins (needs P2.3)
   3.4 Census rehearsal; reset-driver rehearsal if P2.4 approves retirement

P4 Production database [AUTH each step]  (needs P3 green)
   PITR point -> preflights -> manual migrate to 0069 (lock_timeout) -> grants -> REVOKEs
   -> validation -> identity switch-on -> read-only census (archive of the old bank)

P5 Merge and deploy [AUTH]               (needs P1.1 green CI, P1.2/1.3 set, P4 done)
   Merge PR with a merge commit -> Render deploys (migrate is a no-op) -> post-deploy checks
   (/healthz, a learner submission, a PDF-upload smoke test)

P6 First production question certification [AUTH, paid Judge0]   (needs P5, P2.3)
   One canonical question through the full chain on production; Judge0, 5 languages; activation
   (still not served: D6 is OFF)

P7 Fresh canonical bank (QP-G97) [AUTH per Judge0 campaign]       (needs P6)
   Author and certify to the coverage agreed in D-A6

P8 Old-bank retirement per D-A1..D-A5 [AUTH]   (needs P7 ready and eligible for serving, plus P9: owner decision)
   Withholding switch built and soaked (D-A4) -> branch rehearsal -> PITR -> retire + demote the 6 trusted
   questions (D-A5) -> verify -> census

P9 D6: canonical serving ON [AUTH, separate decision]   (needs P7; normally before or with P8)
```

## 2. Tracked items

| Item | Phase | Owner / gate | Evidence today | Status |
|---|---|---|---|---|
| CI on the release commit (GR-208) | done | — | GitHub Actions run 51790162615, green | **CLOSED** |
| Release PR and its own CI run (E-G96-03, tracked as GR-225) | P1.1 | owner opens the PR | frontend unit tests green locally (232/232) and in push runs 51790162615, 51795156810 and 51799726068 | **OPEN** until the PR run passes |
| Required checks on `main`; Render deploy trigger (GR-222) | P1.2–1.3 | owner (GitHub and Render settings) | none | OPEN |
| Disabled production schedules (GR-224) | P1.4 | owner | public API: `disabled_inactivity` since 2026-12-01; maintenance and validation failed for a month before | OPEN |
| Gemini old-key deletion and Render's new key | P1.5 | owner verification (rotation done 2026-12-12) | owner confirmation pending | OPEN |
| Migration 0069 acceptance (GR-203) | P2.1 | owner | locally rehearsed; reviewed by Agent F | OPEN |
| Decisions B-1, B-2, B-4; GR-210 | P2.2 | owner | options in the runbook and register | OPEN |
| Three distinct staff identities | P2.3 | owner | none named | OPEN |
| Question-bank strategy (D-A1..D-A6) | P2.4 | owner | Decided 2026-12-25: "Retire + fresh bank first" (reconciliation doc §7) | **DECIDED** (planning; D-A6 coverage open) |
| Neon rehearsal; migration 0069 on a branch | P3 | [AUTH] | package prepared; local rehearsal on PG 17.11 | **NOT RUN** |
| Grants, REVOKEs, census role memberships (GR-207, GR-214) | P3–P4 | [AUTH] | SQL prepared and rehearsed locally | NOT RUN |
| Operator-identity switch-on | P3.3–P4 | [AUTH] | identity SQL rehearsed locally | NOT RUN |
| Production migration to 0069 | P4 | [AUTH] | — | NOT RUN |
| Merge and deploy | P5 | [AUTH] | — | NOT RUN |
| First production question certification | P6 | [AUTH, paid] | — | NOT RUN |
| Fresh canonical bank | P7 | QP-G97 | — | NOT STARTED |
| Old-bank retirement | P8 | [AUTH] | locally rehearsed (reset plan §9) | NOT PERFORMED |
| D6: canonical serving | P9 | separate owner decision | `SPARKLM_CANONICAL_SERVING` OFF | OFF |

## 3. Judge0 evidence, by class (never merged)

| Class | What exists | Date | Label |
|---|---|---|---|
| Local automated tests | Five-language pipeline tests; full suites green on PG 15 and 17.11 | 2026-12-25 | TESTED LOCALLY |
| Mock / provider tests | Execution, grading, certification and refusal paths with a mocked Judge0 | QP-G90 to QP-G96 | MOCKED |
| Real provider metadata check | 7 GETs: Judge0 1.14.0; all 5 runtimes match policy; limits accepted. GO | 2026-12-19 | LIVE JUDGE0 |
| Connectivity smoke test | 5 tiny submissions Accepted | 2026-12-11 | LIVE JUDGE0 (not certification) |
| Live controlled canary, **local non-production database** | Python, JavaScript, Java, C and C++ PASS for one canary question; Oracle 24/24; quality gate PASS; 220 possibly-billed submissions of a 298 ceiling | 2026-12-19 and 2026-12-24 | LIVE JUDGE0 (local) |
| **Production question certification** | none | — | **NOT RUN** |

No further paid Judge0 submission is authorised.

## 4. Register reconciliation (QP-G96 additions GR-201..225)

| Status | Entries |
|---|---|
| Closed or resolved | GR-201, 202, 203 (code; owner review pending), 205, 208, 212 (by design), 215 (by design), 217 |
| Enforced by the gate, dated | GR-218 (2027-03-31 Pillow exception; 2027-05-31 meteorjson sunset) |
| Open, owner action | GR-204, 207, 209 (build id), 210, 214, 222, 224, 225 (E-G96-03: the PR run) |
| Open, QP-G97 | GR-206, 213, 216, 219, 220, 221, 223 (scope decision recorded) |
| Recorded | GR-211 |

The full text is in `register_qpg96.md`.

## 5. Neon rehearsal and recovery package (index)

Everything is prepared and **NOT RUN** on Neon. The authoritative procedure is `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`: §3–§5 set-up, §6 sequence, §7 rollback, §8 go/no-go. Verify the files first against the plan's §2 checksums. Since 2026-12-25 those are the git-stored (LF) checksums at `3cca57a`, the same on every platform, computed with `git show <commit>:<path> | sha256sum`.

| Plan step | File or tool (`docs/release/qpg96_sql/` unless noted) | Kind | Go / stop | Recovery if it fails |
|---|---|---|---|---|
| 6.1 | `00_preflight_readonly.sql` | read-only transaction | P1–P10: production must be exactly at 0054, with a single owner | none needed (read-only) |
| 6.1 (GR-214) | `05_census_membership_preflight_readonly.sql` | read-only transaction | census role memberships | none needed |
| 6.2 | `qpg96_branch_migrate.py` (plan only) | writes nothing | any refusal (exit 2) is a STOP | none needed |
| 6.3 | `qpg96_branch_migrate.py --apply` | schema DDL on the branch | every step OK; under 60 s each; no lock timeout | delete the branch and start a new one; never repair, never migrate backwards |
| 6.4 | `40_trigger_function_inventory.sql` | read-only | I1–I8 (leaf 0069, 50 triggers, 21 functions) | — |
| 6.5 | `backend/LearnLM/scripts/qpg96_neon_verify.py --stage migrations` | read-only | 6/6 | — |
| 6.6 | `10_roles_and_grants.sql` | DDL/DCL, one transaction | COMMIT, no error | delete the branch |
| 6.7 | `20_census_revokes.sql` (Part B needs B-1) | DCL, one transaction | COMMIT; a Part C exception is a STOP | delete the branch |
| 6.8 | `30_post_grant_validation.sql` | read-only | V1–V9 | — |
| 6.9 | `qpg96_neon_verify.py --stage grants` | read-only | 20/20; re-run 6.6 and 6.7 to prove idempotency | — |
| 6.10 (optional) | `identity_00` → `01` → `02` → `02b` → `03` → `04` → `05` → `06` → `07` | identity set-up, only if authorised | per `SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md` | `identity_90_rollback.sql`; R1 (`enforced = false`) |
| P8 (later) | `reset_00_inventory_readonly.sql`, `reset_90_verify_readonly.sql` | read-only | the reset plan §8 expected values | no in-app rollback: PITR, preceded by the withholding soak (D-A4) |

**Production recovery (P4).** Record a PITR timestamp, or create a branch at that point, immediately before migrating. Rollback means restoring or switching to it, then a revert PR. Never migrate backwards: the reverse guards refuse once evidence exists.

## 6. Still unauthorised

- Merging into `main` or pushing to it.
- Triggering a Render deployment.
- Creating or accessing a Neon branch.
- Running migration 0069, SQL, grants, REVOKEs or the census on production.
- Any production question-bank deletion, retirement, reset or reseed.
- Paid Judge0 operations.
- Enabling `SPARKLM_CANONICAL_SERVING`.
