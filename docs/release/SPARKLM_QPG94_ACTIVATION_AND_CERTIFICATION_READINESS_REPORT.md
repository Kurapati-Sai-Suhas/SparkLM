# SparkLM — QP-G94 Activation, Certification Reliability and Production Readiness Report

> **QP-G95 corrections (2026-12-18), the text below is kept as written on 2026-12-18 (QP-G94):**
> - The review raised **eleven** findings (G-01..G-11), not ten: nine fixed, one accepted (G-09), and one partly fixed (G-11), whose provider-limits check stays an owner action (GR-158).
> - `runtime_identity --check` makes **7** metadata GETs; `certify_language`, `oracle_execute` and `quality_gate` make 3 each, for one language.
> - Reverse guards that refuse once evidence exists: 0056, 0059, 0061, 0062, 0065, 0066, 0068.
> - Current status: `SPARKLM_QPG95_PRODUCTION_PATH_CLOSURE_REPORT.md`.

**Date:** 2026-12-18
**Branch:** `qp/g94-activation-certification-readiness` (local only; not pushed, not merged)
**Base:** `d31be48` (QP-G93), on top of `3f60987` (Phase A)

## Labels

| Label | Meaning |
|---|---|
| [TEST] | Verified locally by an automated test |
| [CODE] | Read in the code |
| [DOC] | Prepared document |
| [OWNER] | Your statement |
| [NOT RUN] | Prepared, never executed |

## Verdict

**CONDITIONAL GO for the code; NO-GO for production today.**

The QP-G94 engineering is done and verified locally:
- activation writer;
- three distinct people;
- Judge0 execution safety;
- structured trust and serving;
- proved role grants.

The independent review found no blocker. All ten findings were handled: nine fixed, each with a test that fails on the reviewed code and passes on the fix; one accepted and documented.

**Five-language certification has NOT happened.** No request was sent to Judge0 in QP-G94; the campaign is prepared and budgeted (≤ 298 billed submissions, ≈ $0.51).

Production needs, in order:
1. your confirmations (Gemini old key deleted, Render key updated);
2. one unbilled provider-limits check;
3. the authorised campaign;
4. the role, settings and writer-gate work in the preflight.

**Tests (final code, fresh databases):**
- **7,675 passed, 0 failed** on PG 15;
- **7,675 passed, 0 failed** on the exact production server version, PG 17.11;
- 32 skipped and 4 xfailed, all pre-existing; none is a QP-G94 finding.

**Mutation:** 47/47 deliberate defects caught. All QP-G94 work is local only.

---

## 1. What was fixed (by gap)

| Gap | What it was | What is true now | Evidence |
|---|---|---|---|
| **GR-144** activation | No supported way to make a canonical version the question's current content. Promotion, publication and eligibility all require it (Phase A E-01). | `activate_version`: dry run by default; `--apply --confirm` writes **one** append-only row under the question lock. Before the lock and again under it, it re-proves: the version, its digest/artifact/generator, not older than the active one, not RETIRED/BLOCKED, trust UNVERIFIED, and a reason. It is idempotent and checks operator identity. The lock goes through a SECURITY DEFINER function, so the role needs no UPDATE on questions. **Review fix:** it refuses when the host clock is behind the activation in force, and checks that the new row is in force. | 26 + 3 tests; concurrency on two connections [TEST] |
| **GR-153** three people | One person could be technical and educational reviewer | Technical reviewer ≠ educational reviewer ≠ approver. This is enforced at recording, approval (before and under lock), promotion, publication and eligibility. An objection is never refused on these grounds. | 27 tests; G-10 coding fix [TEST] |
| **GR-145** limits | Grading and certification could send different limits (different runtime identity) | One source, `judge0_limits()`: default 5.0 s / 256,000 KB everywhere. A bad value is refused before any request. A certified runtime is never moved silently: `runtime_identity` and now also `certify_language` need `--accept-identity-change`. | 25 tests + G-07 test [TEST] |
| **GR-146** transactions | Provider calls inside one open DB transaction | No provider call with a transaction open (refused). Evidence, identity and the ledger's COMPLETED event go in one short transaction. | [TEST] |
| **GR-147** re-observation | Oracle/gate could run on a drifted runtime | Oracle and gate re-read the provider metadata first. Any drift is refused with nothing sent. | 15 tests [TEST] |
| **GR-148** ledger | A crash meant paying again, and a lost answer was invisible | Durable, append-only ledger. An intent is committed before each POST. Resume replays results and re-polls tokens and never re-POSTs. A lost answer is a SAFE STOP until an operator decides. The budget holds across restarts. **Review fixes:** operator decisions are refused while any process executes the run; no event can follow the end (checked in the database); a run closed mid-flight stops at once; opening and resuming are race-free. | 35 + 11 tests [TEST] |
| **GR-149** cache | Per-request repeated decisions | Per-request memo, plus an optional process cache (OFF). **Review fix:** the key covers every language a decision reads, and an entry expires with the earliest observation. | [TEST] |
| **GR-150** trust report | Substring-matched reasons; the report mixed versions | Structured reason codes. The report shows the evidence the *approved* version rests on, distinguishes absent, stale, incomplete, stand-in and Judge0 certification, and shows activation. Serving filters are kept. | [TEST] |
| **GR-152** grants | Grant lists never tested on real roles | Every command's list was proved on real non-superuser roles on PG 15, 17.11 and 17.12: it succeeds with exactly its list, refuses when any single grant is removed, and holds no extra write. Billed commands check the complete list **before** any provider call. **Review fix:** the ledger operator command is gated, and no role may rewrite or wipe the ledger. | [TEST] |
| **GR-128** wrapper invariant | Unproved | The program built for a learner holds no hidden stdin, expected output or reference, for every language × contract and for the canonical harness. | 16 pass, 4 skipped (v3 is Python-only) [TEST] |
| **GR-157** message | A ledger refusal was reported as "provider failed" | Reported as "the execution ledger refused the campaign". | [TEST] |
| **GR-130 / GR-134** | Plans missing | Legacy cutover plan and operator-identity plan prepared; identity verified locally on three server versions | [DOC][TEST] |
| **GR-97** census | Not run | Gate ready; **not run** (needs a production read authorisation) | [NOT RUN] |
| **GR-139** runtime semantics | Stand-in vs Linux/Judge0 | Unchanged: the canary passes on the stand-in and the mocked Judge0 in all five languages. Real runtime semantics wait for the campaign. | [TEST] partial |

## 2. Why activation matters (plain words)

A question can have several recorded versions: the old ("legacy") columns, and one or more checked "canonical" versions. **Activation is the recorded decision "this exact version is now the question's content".**

Without it, nobody could say which version the reviews and the certification were for. A reviewed version could be promoted while learners saw different content.

So activation is required before promotion, publication and serving (Phase A rule E-01):
- it is append-only, so the history of decisions is kept;
- it can only move forward to newer content;
- it never trusts anything by itself;
- serving stays OFF, so activating a question only *withholds* it from learners until it is certified.

## 3. Judge0 reliability (plain words)

Judge0 is the paid service that runs code. Each submission costs about $0.0017. QP-G94 makes paying for one twice, or losing a paid result, structurally hard:
- **Write down the intent before paying.** Every submission is recorded in the database *before* it is sent.
- **Never resend blind.** If the answer to a submission is lost, the run stops safely. Only an operator can decide whether it was lost; nothing is resent automatically.
- **Resume instead of restart.** After a crash, `--resume` reuses finished results and fetches pending ones with their token. It does not pay again.
- **Budgets survive restarts.** The cap counts every submission that might have been billed, across restarts.
- **One driver at a time.** Two processes cannot run the same work. Since the review fix, an operator cannot close a run that is still executing either. Before, that let the run keep paying and then lose every result.
- **Same runtime, checked.** The runtime is re-observed before the Oracle and the gate; limits come from one source; a certified runtime never moves silently.

## 4. Did five-language certification happen?

**No.** Certification needs real Judge0 submissions, and none were authorised.

What exists:
- the canary (a 12-case `countMatches` question with five reviewed references);
- a reviewed 5-mutant gate file;
- the exact commands and the complete budget.

The canary passes in **all five languages** on two runners:
- the labelled local stand-in (assurance UNKNOWN, NOT ELIGIBLE, test database only);
- the mocked Judge0 (`FakeJudge0`).

This proves the pipeline. It does **not** certify any language. The only live evidence remains the 2026-12-11 smoke test: 5/5 Accepted, runtimes Python 3.11.2, Node 12.14.0, OpenJDK 13.0.1 and GCC 9.2.0.

## 5. Campaign cost

| Stage | Expected | Worst-case plan | Authorised maximum |
|---|---|---|---|
| Certify 5 languages | 180 | 180 | 200 |
| Oracle (Python) | 24 | 24 | 28 |
| Quality gate | 16 | 65 | 70 |
| **Total billed** | **220 (≈ $0.37)** | **269 (≈ $0.46)** | **298 (≈ $0.51)** |

Metadata reads (21) and result polls (220–5,380) are not billed. The budget is enforced per command and across restarts.

## 6. Independent review (Agent E) and the lead's disposition

| Finding | Severity | Disposition | Register |
|---|---|---|---|
| G-01: cache key ignored the reference language's certification/runtime (stale positive up to the TTL) | Major | **Fixed.** The key covers all dependent languages; expiry uses the earliest observation. | GR-168 |
| G-02: abandon/reconcile accepted on an executing run (it kept paying, then lost every result; possible double bill) | Major | **Fixed.** Decisions take the run's lock; database-level closure check on every insert; closed-mid-flight stops at once | GR-169 |
| G-03: activation order followed the client clock | Minor | **Fixed.** Clock refusal plus a post-condition | GR-170 |
| G-04: opening a run was check-then-act | Minor | **Fixed.** Serialised open; an executing run blocks; the new run is locked before commit | GR-171 |
| G-05: resume read the ledger before taking the lock | Minor | **Fixed.** Re-read after the lock | GR-172 |
| G-06: identity lookup read the `default` database | Minor | **Fixed** | GR-173 |
| G-07: certification could silently move the configured runtime | Minor | **Fixed.** Needs `--accept-identity-change` | GR-174 |
| G-08: ledger outside the role contract | Minor | **Fixed.** Every deny-list protects it; the command is gated; its list is proved minimal | GR-175 |
| G-09: the lock function can lock any question | Nit | **Accepted, documented** | GR-176 |
| G-10: three-person reason mis-coded | Nit | **Fixed** | GR-177 |
| G-11: limits always sent; provenance could 500 after the POST | Minor | Provenance part **fixed**; the provider-maximum check is an owner action | GR-158 |

**Proof that each fix is real:** the 25 new regression tests (`test_qpg94_review_fixes.py`, plus one in `test_execution_identity.py`) were run against the **reviewed snapshot**, where **all fail**, and against the fixed tree, where all pass. The mutation results are in §8.

## 7. Production readiness

See `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md`. **Today: NO-GO for production.**

Missing:
- your Gemini confirmations;
- the unbilled provider-limits check (GR-158);
- Neon branch rehearsal of migrations up to **0068**;
- roles and grants applied;
- settings for per-person operator aliases (GR-156);
- real gates on four writers that still refuse production (GR-155);
- the certification campaign.

None of these was attempted, as instructed.

## 8. Tests

| Evidence | Result |
|---|---|
| Full suite, PG 15 (fresh database) | **7,675 passed, 0 failed**, 32 skipped, 4 xfailed |
| Full suite, exact PG 17.11 (fresh database) | **7,675 passed, 0 failed**, 32 skipped, 4 xfailed |
| Review regression tests on the reviewed snapshot / on the fix | 25 fail / 25 pass |
| Mutation (copy of the tree, byte-exact restore) | **47/47 killed**: E's 26 + the lead's 21. G-M15 needed one added test. |
| Static: flake8 error classes, compileall, `git diff --check`, secret scan (counts) | all 0 / OK |
| Owner's 63 protected files; 12 other worktrees | unchanged |

Details are in `SPARKLM_QPG94_TEST_EVIDENCE_INDEX.md`.

## 9. Research claims that are NOT validated

From `SPARKLM_QPG94_RESEARCH_VALIDATION_PLAN.md` (Agent F). **No learner data was collected, no experiment run, no learning gain claimed.**

| Claim | Status |
|---|---|
| Trust-gated learner modelling improves learning or calibration | **Unvalidated hypothesis** |
| Certified questions have low false-accept / false-reject rates | **Unmeasured.** The protocol is designed (Clopper–Pearson bounds, cluster-aware analysis); it needs a supply of certified questions. |
| Mutation kill rates stand for real faults | **Unvalidated** (surrogate faults) |
| Per-language calibration | **Unmeasured** |
| Isomorph equivalence across languages | **Unvalidated** (GR-165) |
| Any learner-facing benefit | **No evidence.** A consent and governance framework (GR-164) is required before any study. |

## 10. Owner actions

See `SPARKLM_QPG94_OWNER_DECISION_AND_BUDGET_CHECKLIST.md`. In short:
1. Confirm the old Gemini key is deleted and Render holds the new key (rotation itself is done).
2. Authorise the unbilled provider-limits check.
3. Authorise the canary campaign: ≤ 298 submissions, non-production database.
4. Name three distinct reviewers.
5. Authorise the production steps one by one, when ready.

## 11. Gemini status

| Item | Status |
|---|---|
| Rotation | **COMPLETED** (owner-confirmed 2026-12-12) [OWNER] |
| Old key deleted | Awaits owner confirmation; checking it would require using the exposed key |
| Render key | Awaits owner confirmation |
| Local key | Present, and not the exposed format [TEST] |
| Tracked tree | 0 matches [TEST] |
| History | Kept as an audit record |

## 12. Register

Full register: `register_qpg94.md`. GR-01..154 are preserved with history. New IDs:
- GR-155..167: QP-G94 work and research;
- GR-168..177: review findings.

## 13. Not done (by instruction)

- No Judge0 request of any kind.
- No production connection or SQL.
- No census.
- No grants applied.
- No Render change.
- No flag activation.
- No deploy, push or merge.
- No reseed.
- No learner data.
