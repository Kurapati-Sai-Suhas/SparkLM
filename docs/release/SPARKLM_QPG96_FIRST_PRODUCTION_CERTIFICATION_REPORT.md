# SparkLM QP-G96 — First Production Certification Report

**Date:** 2026-12-25

**Headline: PRODUCTION CERTIFICATION = NOT RUN.** No question version is production-eligible. The five-language certification below ran on the **real Judge0** against a **local, non-production database**. It shows that the pipeline works end to end against the real provider. It does **not** certify anything in production.

**Evidence labels:** LIVE JUDGE0 · TESTED LOCALLY · NOT RUN · OWNER APPROVAL REQUIRED

## 1. What production certification needs, and why it has not run

| Prerequisite | Status |
|---|---|
| Release deployed (migrations to 0069, grants, census REVOKEs) | NOT RUN: runbook §3, each step [AUTH] |
| `learnlm_certify_rw` role in production (GR-155) | Prepared in `10_roles_and_grants.sql`; NOT RUN |
| Per-person operator logins (GR-106 / GR-203) | Prepared (0069 plus `identity_*.sql`); NOT RUN |
| A canonical question version through the full chain in production | None exists |
| Owner authorisation of a billed campaign on production | Not given |

## 2. Live Judge0 canary (LIVE JUDGE0, local non-production database `learnlm_g95_canary`)

| Item | Result |
|---|---|
| Provider | Judge0 CE 1.14.0 (RapidAPI), POLL mode, 5.0 s / 256000 KB limits accepted against the reported maxima |
| Metadata check (2026-12-19) | GO: 7 unbilled GETs; all five runtimes match policy |
| Python 3.11.2 | PASS (36 submissions) |
| JavaScript (Node.js 12.14.0) | PASS (36) |
| Java (OpenJDK 13.0.1) | PASS (36) |
| C (GCC 9.2.0) | PASS: 20 sent on Dec 19, stopped by the run deadline; on Dec 24 the resume re-polled 1 token (unbilled) and sent 16 more |
| C++ (GCC 9.2.0) | PASS (36) |
| Oracle (Python) | 24/24 SUCCESS |
| Quality gate | PASS (every reviewed mutant killed) |
| Spend | **220** possibly billed submissions out of a ceiling of 298; 0 pending, 0 unknown; all 7 ledger runs COMPLETED |
| Assurance level | MONITORED (stand-in for production) |
| Key handling | Key read only by the hidden loader; evidence scan found 0 key occurrences |

**Attribution (GR-211):** the 2026-12-19 steps ran through the guarded script, with the LIVE label, within the owner's "Authorise both" answer and within every cap. The actor cannot be attributed from the logs. The lead finished the campaign on 2026-12-24, after the owner re-confirmed.

## 3. Path to the first production certification (each step OWNER APPROVAL REQUIRED)

1. Deploy the release (runbook §1–§3), after CI is green on the PR (GR-208).
2. Create personal operator logins and the certify role (runbook §5.1).
3. Build the first canonical question version through the three-person chain: author, reviewer, approver.
4. Certify each language: 36 submissions per language with a hard cap. Rehearse on a non-production alias first. The canary tool's two-key gate applies.
5. Record the certifications, then make the activation decision. Serving needs D6.

## 4. Verdict

| Scope | Verdict |
|---|---|
| Pipeline against the real Judge0, all five languages | **Operational** (LIVE JUDGE0, local database) |
| Production certification | **NOT RUN** |
| Production-eligible versions | **None** |
