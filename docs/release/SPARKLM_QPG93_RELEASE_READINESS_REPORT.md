# SparkLM — QP-G93 Release Readiness Report (Phase B)

> **Superseded for GR-143 by QP-G94 (2026-12-18):** rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.

**Date:** 2026-12-12. **Release candidate:** `3f60987` on `qp/g91-canonical-pipeline-completion` (local only). **This report:** branch `qp/g93-release-readiness`, worktree `wt-qpg93`. No production change of any kind was made.

---

## 1. EXPLANATION FOR THE PROJECT OWNER — BEGINNER-FRIENDLY

**Verdict for December 18: CONDITIONAL GO.**

- The **code** is a finished, heavily tested local release candidate: 7,100 automated tests pass, an independent reviewer's 13 findings are fixed or tracked, 33 planted bugs were all caught or explained, and a full rehearsal on a fresh database (including PostgreSQL 17.11, production's exact version) behaved exactly as designed.
- It is **safe to deploy for today's learners** once the migrations are rehearsed: with the new switches off, learners see exactly what they see now.
- But the **headline goal — trusted five-language questions in production — is not reached yet**, and cannot be reached by engineering alone. Four things need you: (1) rotate the leaked Gemini key; (2) decide on the "activate version" command, without which no new-style question can ever become trusted; (3) authorize the 180-submission Judge0 certification campaign (≈ $0.31); (4) authorize the production steps (database branch rehearsal, roles, migrations, deploy).

So: **GO** for a careful production rollout of the release candidate with the canonical features switched off, **conditional** on the named owner actions; **not yet** a five-language certified release.

---

## 2. Authoritative status matrix

Statuses: VERIFIED LOCALLY · VERIFIED AGAINST LIVE EXTERNAL SERVICE · IMPLEMENTED BUT NOT LIVE-VERIFIED · PREPARED BUT NOT EXECUTED · BLOCKED BY OWNER AUTHORIZATION · NOT IMPLEMENTED · NOT APPLICABLE.

| Area | Item | Status | Evidence |
|---|---|---|---|
| Canonical lifecycle (S8) | `--version` Oracle, gate, reviews, approval, promotion, publication, trust report; artifact schema v2 | VERIFIED LOCALLY | `test_qpg91_canonical_chain.py`; Phase A report §5 |
| | Activation writer (needed to promote any canonical question) | NOT IMPLEMENTED — BLOCKED BY OWNER AUTHORIZATION | GR-144 |
| Per-language runtime | Judge0 CE runtimes 92/63/62/50/54 = Python 3.11.2 / Node 12.14.0 / OpenJDK 13.0.1 / GCC 9.2.0 ×2; print-42 Accepted | VERIFIED AGAINST LIVE EXTERNAL SERVICE | `reports/qpg91/judge0_first_check.json` |
| Per-language certification | Python, JavaScript, Java, C, C++ on the local stand-in | VERIFIED LOCALLY (stand-in, NOT ELIGIBLE) | rehearsal; tests |
| | Judge0 certification, any language | BLOCKED BY OWNER AUTHORIZATION (180 submissions) | Phase A §6 |
| S12 Judge0 runner | budget, host, runtime match, polling, provider-failure handling | IMPLEMENTED BUT NOT LIVE-VERIFIED (fake Judge0 only) | `test_qpg91_judge0_*` |
| S10 serving | certified-language serving, flag `SPARKLM_CANONICAL_SERVING` | VERIFIED LOCALLY; flag OFF; activation BLOCKED BY OWNER (D6) | `test_qpg91_serving_*` |
| Migrations | 0055–0066 on PG 15.4 / 17.12 / **17.11** (probe 27/27 each; upgrade with data, no row rewritten) | VERIFIED LOCALLY | Phase A §9 |
| | Neon branch rehearsal; production migration | PREPARED BUT NOT EXECUTED | runbook §2, §4 |
| Roles / grants | QP-G90 matrix + canonical grants + certify/version/educational roles | PREPARED BUT NOT EXECUTED (canonical grants untested vs real role, GR-152) | runbook §3 |
| Operator identity (GR-106) | login ↔ staff check, DB triggers | VERIFIED LOCALLY; production activation BLOCKED BY OWNER (GR-134) | `test_qpg90_operator_identity.py` |
| Tests | full suite | VERIFIED LOCALLY: **7,100 passed, 0 failed, 1 skipped, 4 xfailed** | Phase A §10 |
| Mutation | 33 mutants | VERIFIED LOCALLY: 32 behavioural kills, 1 equivalent, 0 survivors | Phase A §11 |
| Reseed | local synthetic rehearsal (PG 15.4, PG 17.11) | VERIFIED LOCALLY: AS EXPECTED | Phase A §13 |
| | production reseed | BLOCKED BY OWNER AUTHORIZATION (not required for deploy) | runbook §12 |
| Census (GR-97) | SELECT-only census | PREPARED BUT NOT EXECUTED | `docs/HISTORICAL_CENSUS_RUNBOOK.md` |
| Security | current tree secret scan | VERIFIED LOCALLY: no Gemini/OpenAI/GitHub key patterns; two DB URLs are synthetic test strings | §4 |
| | Gemini key in public history | BLOCKED BY OWNER AUTHORIZATION (rotation unconfirmed; pattern still present in 3 historical commits) | GR-143 |
| Deployment | Render deploy, health checks, smoke tests | PREPARED BUT NOT EXECUTED | runbook §10 |

## 3. Critical and high gaps still open

| GR | Severity | What | Owner of the fix |
|---|---|---|---|
| GR-143 | Critical | Gemini key reachable in public history | Owner (rotate) |
| GR-144 | Major | No activation writer → no canonical question can be trusted | Owner decision, then engineering |
| GR-11 | Major | No Judge0 certification yet | Owner authorization (180 submissions) |
| GR-107 | Major | Production needs migrations 0055–0066, grants, new roles | Owner authorization |
| GR-130 | Major | GR-115 cutover: existing approvals cannot promote/publish | Owner, per runbook §6 |
| GR-134 | Major | Production uses shared logins; operator identity not provable | Owner (per-person logins) |
| GR-01/02 | Critical (research) | No learner data; tiny trusted item supply | Out of release scope |
| GR-145 | Minor | Judge0 limits mismatch (certification vs grading) | Owner (set 5 / 256000) |

All other open items are minor or nits and are listed with status in `register_final.md`.

## 4. Security and secret review

- Current tracked tree (`3f60987`): 0 files matching Gemini (`AIza…`), OpenAI (`sk-…`) or GitHub (`ghp_…`) key patterns. Two files contain `postgres://user:pass@host` strings — both synthetic test inputs (`db.internal`, `host`), not credentials.
- Git history: the Gemini key pattern appears in **3** commits. Deleting files does not remove it; **only rotation in the provider console makes it safe**. No evidence of rotation has been supplied, so GR-143 stays open.
- Reports: `judge0_first_check.json` contains only RapidAPI request IDs (64-hex), no key; no report contains a key, token, password or personal billing detail. The Judge0 key was never printed.
- New code logs and stores sanitized provider text only (URLs, query strings, tokens stripped; Phase A §6).

## 5. Evidence index

| Evidence | Location |
|---|---|
| Phase A report | `reports/qpg91/SPARKLM_QPG91_G92_INTEGRATED_ENGINEERING_REPORT.md` |
| Register (Phase A) and final consolidated | `reports/qpg91/register_g91.md`; `reports/qpg93/register_final.md` |
| Judge0 account diagnosis + live first check | `reports/qpg91/SPARKLM_JUDGE0_ACCOUNT_DIAGNOSTIC_REPORT.md`, `judge0_first_check.json` |
| Deployment runbook / owner checklist | `reports/qpg93/` (also `docs/release/` in `wt-qpg93`) |
| Judge0 runner design | `docs/JUDGE0_RUNNER.md` |
| Reseed rehearsal runbook | `docs/LOCAL_RESEED_REHEARSAL.md` |
| Census runbook | `docs/HISTORICAL_CENSUS_RUNBOOK.md` |
| Operator identity | `docs/OPERATOR_IDENTITY.md` |
| Previous milestones | `reports/qpg89/`, `reports/qpg90/` |

## 6. Decision

**CONDITIONAL GO** for December 18:
- **Go** to start the production sequence (runbook §2 → §4) with `SPARKLM_CANONICAL_SERVING` OFF and operator-identity enforcement OFF, once the owner authorizes each step and has rotated the Gemini key.
- **Not yet** a five-language certified release: requires the activation writer (GR-144) and the Judge0 certification campaign (GR-11), then D6.
- **No-go conditions** (stop if any occurs): the Neon branch rehearsal shows unacceptable lock times on `groups_codesubmission`; any grant gate fails in dry-run; `/healthz` or learner Run/Submit fails after deploy.

## 7. IEEE REVIEWER ATTACK — METHODOLOGY GAP AUDIT

1. **"Release-ready" rests on local evidence.** Every database, migration and lifecycle claim was verified on local Docker; Neon (pooler, roles, partition lock timing) is unobserved.
2. **The Judge0 evidence is a five-program smoke test.** Grading parity, limits, signals and real 429 behaviour are untested live; the runner is verified only against a fake built from our own expectations.
3. **The most serious defect of the phase (E-01) was invisible to 7,000 passing tests** and found only by an adversarial reviewer — the suite's ability to detect cross-component semantic errors is limited and unquantified.
4. **PG 17.11 uses a copied pgvector build**, not production's binary.
5. **Mutation testing is targeted** (33 mutants on new guards) and partly lead-proposed; it is not codebase-wide adequacy.
6. **Owner-dependent items dominate the critical path**; the engineering schedule cannot guarantee Dec 18 for the five-language goal.
7. **No learner outcome evidence** exists for any of this (GR-01); trustworthiness of grading is necessary, not sufficient, for educational value.
