# SparkLM — QP-G95 Production-Path Closure Report

**Date:** 2026-12-19
**Branch:** `qp/g95-production-path-closure` (local only; not pushed, not merged)
**Base:** QP-G94 `53f1c6f`, which builds on QP-G93 `d31be48` and Phase A `3f60987`

## Labels

| Label | Meaning |
|---|---|
| [TEST] | Verified locally by automated test |
| [CODE] | Read in code |
| [DOC] | Prepared document |
| [MOCK] | Mocked Judge0 only |
| [NOT RUN] | Prepared, never executed |

## 1. Verdicts (separate; none of them means "done everywhere")

| Area | Verdict | Why |
|---|---|---|
| **Local engineering code** | **CONDITIONAL GO** | GR-155, GR-156, GR-159 and GR-160 closed in code; GR-154 race-tested; the independent review found no Blocker or Major, and its 4 Minor findings are fixed or documented. Full suite **8,003 passed, 0 failed** on PG 15 and exact PG 17.11 (fresh databases); 16/16 lead mutants caught. |
| **Real Judge0 five-language certification** | **NOT DONE (0 languages)** | No live request was made. The canary tooling is ready and tested on the mocked Judge0 only. It needs your two authorisations. |
| **Production database readiness** | **NO-GO** | Roles, grants and REVOKEs not applied; per-person logins not created; Neon branch rehearsal not run; Neon `-c role=` on the direct endpoint unverified. |
| **Production deployment readiness** | **NO-GO** | Additionally: the unbilled provider-limits check (GR-158) has not been authorised or run. Deploying makes every learner submission send 5 s / 256,000 KB. |
| **Canonical serving readiness** | **NO-GO** | `SPARKLM_CANONICAL_SERVING` stays OFF (D6). It needs a language certified on **production** evidence, plus activation and a three-person approval. |
| **Research and educational claims** | **NOT VALIDATED** | Five learners, zero eligible interactions, no learning-gain evidence. The adaptive-learning proposal is a plan only. |

## 2. Starting point (QP-G94, verified at the start of QP-G95)

- HEAD `53f1c6f`; working tree clean; 14 worktrees; owner's 63 protected files unchanged.
- QP-G94 delivered:
  - the activation writer;
  - the three-person rule;
  - Judge0 execution safety (ledger, resume, caps, re-observation, one limits policy);
  - structured trust and serving;
  - proved role lists;
  - 7,675 tests passing on PG 15 and PG 17.11.
- Real Judge0 certification: zero languages.

## 3. What each QP-G95 agent changed

| Agent | Work | Result |
|---|---|---|
| **A** (GR-155, GR-159, D-01) | Real production gates for `version_record_canonical`, `question_versions --apply`, `certify_language`, `educational_review_record` (`ops.gate_canonical_writer`); a token-free ledger view and column-level grants; census REVOKE; D-01 sibling lock | Also found and fixed: **deny-lists missed column-level grants** (GR-179, Major); educational role missing `SELECT question` (GR-180). `test_qpg95_writer_gates.py` (29) and `test_qpg95_ledger_access.py` (20). |
| **B** (GR-156) | `common/operator_aliases.py`: per-person logins plus `-c role=`, direct endpoint, no fallback, fail-closed, secrets never printed; 13 operator aliases plus the verified non-production `canary` alias and `assert_non_production` | `test_qpg95_operator_aliases.py` (146); real PostgreSQL (session_user, current_user) = (person, service role); 19/19 own mutants caught |
| **C** (GR-160) | Learner execution accepts only a wrapper byte-identical to a generated template; every hand-written wrapper is refused before any provider call on Run, Submit and the agent tool | RED: 9 attack wrappers ran and 6 leaked before the fix. `test_qpg95_custom_wrappers.py` (70). |
| **D** (audit, GR-154, review) | Real two-connection race tests for promotion and publication vs educational REJECT; GR-158 count (7); D-02 vacuous limits check; doc contradictions; adversarial review of the integrated tree | No Blocker or Major. M-1..M-4 and N-1..N-6 handled (§5). |
| **E** (plan only) | Adaptive-learning and learner-data architecture proposal | 13 code findings on learner data (GR-190..194); R0–R5 governance; model ladder; **no implementation** |
| **F** (canary) | `scripts/qpg95_canary_campaign.py`: prepare, plan, execute, status, decide; guarded local non-production database; two-key live authorisation; 298 campaign ceiling | `test_qpg95_canary_campaign.py`; mocked campaign spends exactly 220 |
| **Lead** | Integration of every cross-file patch; D-02 fix; review fixes M-1/M-4/N-2; docs; register GR-178..200; final tests and commit | — |

## 4. What the integrated system genuinely proves (locally)

- **No writer is ungated.** A production writer runs only as its own service role, holding exactly its proved grants and nothing forbidden, and is checked before any write or Judge0 request. Proved with real non-superuser PostgreSQL logins: every single missing grant and every extra forbidden grant is refused, with the database unchanged. [TEST]
- **Column-level grants are caught.** A role cannot pass a gate by holding a column-level write that a table-level check would miss. [TEST]
- **Per-person database identity works.** It works on real PostgreSQL 15 and 17.11, and a missing configuration never falls back to a shared or production login. [TEST]
- **Judge0 tokens are readable only by the two roles that resume billed runs.** Every other writing role that could read one fails its gate. [TEST]
- **A learner can never execute a hand-written wrapper.** Hidden data in such a wrapper cannot reach a learner by any path tested, including encoded forms. [TEST]
- **Promotion and publication cannot rest on an educationally rejected version.** This holds under real concurrent connections, in every order. [TEST]
- **The canary cannot touch production, overspend or resend blindly.** It runs only against a fresh local database, with both owner authorisation keys, within a 298-submission ceiling, and never sends a blind resubmission. [TEST][MOCK]

## 5. Independent review (Agent D, integrated tree) and disposition

| Finding | Severity | Disposition | Register |
|---|---|---|---|
| M-1 token readable by non-token roles that still pass their gates | Minor | **Fixed**: `LEDGER_TOKEN_DENY` on six roles' deny-lists, plus a test | GR-195 |
| M-2 a bad alias variable on Render stops the site | Minor | **Documented**: preflight §1.5 | GR-196 |
| M-3 the learner gate changes grader identity, so older legacy chains go stale | Minor | **Accepted** (fail-closed) and documented | GR-197 |
| M-4 libpq environment can bypass the canary's loopback guard | Minor | **Fixed**: the libpq variables are cleared, and each connection's *client-side* resolved address (`ConnectionInfo.hostaddr`) must be loopback. The reviewer's `inet_server_addr()` was not usable: behind Docker's port mapping it returns the container's own address. | GR-198 |
| N-1 contradictory grants-doc text | Nit | **Fixed** | — |
| N-2 canary ledger reads loaded the token column | Nit | **Fixed** | — |
| N-3 unlocked ORACLE_VERIFIED pre-check / message | Nit | Open, low risk | GR-182 |
| N-4 unattributed local `question_versions --apply` | Nit | Open, acceptable locally | GR-199 |
| N-5 certify refusal type | Nit | **No change needed**: `GateFailure` is a `CommandError` subclass, so the canary already classifies it REFUSED | — |
| N-6 census REVOKE timing | Nit | **Fixed** in the runbook | — |

## 6. Still blocked

- **Real Judge0 certification.** Needs your authorisation (2b). The free metadata check is a separate authorisation (2a).
- **Production.** Every step needs its own "yes":
  - Neon branch rehearsal to 0068;
  - roles, grants and census REVOKEs;
  - per-person logins, plus Neon direct-endpoint verification;
  - the provider-limits check;
  - deploy, census, cutover, operator identity.
- **Learners.** No learner sees canonical questions until D6 and a production certification.

## 7. What the owner must authorise (in order)

See `SPARKLM_QPG95_OWNER_ACTION_AND_CANARY_CHECKLIST.md`.
1. Confirm the old Gemini key is deleted and Render holds the new key.
2. Authorise (a) the free metadata check and (b) the canary, at most 298 submissions (about $0.51).
3. Name three reviewers.
4. Production steps one by one.

## 8. Is it safe to deploy?

**Not yet.** The code is ready for review, but deployment would:
- change learner grading limits without the provider check (GR-158);
- migrate production to 0068 without a branch rehearsal;
- run with no production roles or REVOKEs applied.

Deploying is a separate decision from enabling canonical serving, which stays OFF.

## 9. What comes after QP-G95

1. **The authorised canary.** Five languages on the real Judge0, recorded locally. It proves the real runtimes, limits, ledger and resume.
2. **Production path.** Neon branch rehearsal, roles, logins, deploy, then the census and the cutover.
3. **The first production certification** under `learnlm_certify_rw`.
4. **QP-G96 and later: the adaptive-learning track.** It follows the proposal:
   - documents and offline simulation first;
   - then the append-only learner-event pipeline, one authorised migration;
   - then consented logging (R2);
   - then baseline learner models. Transformer models stay an offline research candidate only.

## 10. Why the data pipeline and baseline models come before a production Transformer

- A learner model is only as good as the attempts it learns from.
- Today there are five learners and zero eligible interactions.
- Production Elo is mixed with Judge0 run time (GR-190).
- The topics are 19 LeetCode tags rather than real skills (GR-193).
- Canonical submissions are not yet evidence (GR-192).

A Transformer trained on that would learn noise, and nobody could tell. So the order is:
1. Build a trustworthy, consented, append-only event record.
2. Fit simple, explainable baselines: base rate, item mean, Elo, PFA and LKT.
3. Measure calibration per language and subgroup.

Only a model that beats those baselines on held-out learners earns a place, starting in shadow mode.

## 11. Gemini status

| Item | Status |
|---|---|
| Rotation | Complete, owner-confirmed 2026-12-12 |
| Old-key deletion and Render update | Await owner confirmation |
| Tracked tree | 0 matches [TEST] |

## 12. Register

`register_qpg95.md`: GR-01..177 preserved with their QP-G94 status as history. New in QP-G95: GR-178..200.

## 13. Not done (by instruction)

- No Judge0 request of any kind, including the metadata check.
- No Neon or production connection.
- No production SQL, grants or REVOKEs.
- No Render change.
- No flags.
- No push, merge or deploy.
- No learner data.
- No production model.
