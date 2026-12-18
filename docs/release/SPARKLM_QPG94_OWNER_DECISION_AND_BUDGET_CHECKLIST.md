# SparkLM — QP-G94 Owner Decision and Budget Checklist (2026-12-18)

Every item below needs **you**. Nothing here has been done for you:
- no Judge0 request;
- no production connection;
- no deploy, push or merge.

Each item says what to decide, what it costs, and how to confirm it. Never paste a key, password or token into a chat. Confirm in words only, for example "old key deleted, 2026-12-19".

## A. Security — Gemini key (GR-143)

| # | Item | Status | What you do |
|---|---|---|---|
| A1 | Rotate the exposed Gemini key | **DONE**: you confirmed the rotation on 2026-12-12 | Nothing. You will not be asked again. |
| A2 | Old key deleted or disabled in Google's console | Not verifiable by the assistant: checking would mean using the exposed key | In Google AI Studio → API keys, confirm the old key is gone or disabled. Reply "old key deleted" with the date. |
| A3 | New key stored on Render | Not verifiable by the assistant (no Render access) | In Render → service → Environment, confirm `GEMINI_API_KEY` was updated on or after 2026-12-12. Do not copy the value anywhere. |
| A4 | Local environment | Checked by format only: a key is present and it is **not** the exposed key's format | Nothing. |
| A5 | Git history | The pattern stays in 3 historical commits as an audit record. Rotation is the fix; history rewriting is not recommended. | Nothing, unless you separately decide on a history rewrite. |

## B. Judge0 certification campaign (non-production canary): decide and budget

This is the only step that spends money. Nothing has been sent to the live provider in QP-G94.

**What it is.** Each run uses one practice question, `countMatches`, on a **non-production** database. It does three things:
- certifies the five languages: Python, JavaScript, Java, C and C++;
- runs the reference twice per case ("Oracle");
- runs the 5-mutant quality gate.

It is the first real five-language certification. It does not touch learners or production.

| Stage | Billed submissions, expected / worst-case plan | Budget to authorise (`--max-submissions`) |
|---|---|---|
| Certify, per language (12 cases × 3 probes) | 36 / 36 | 40 |
| Certify, 5 languages | 180 / 180 | 200 (5 × 40) |
| Oracle, Python (12 cases × 2 runs) | 24 / 24 | 28 |
| Quality gate (5 mutants) | 16 / 65 | 70 |
| **Total** | **220 / 269** | **298** |

- **Cost** at $0.0017 per submission:

  | Case | Submissions | Cost |
  |---|---|---|
  | Expected | 220 | **≈ $0.37** |
  | Worst-case plan | 269 | ≈ $0.46 |
  | Absolute maximum | 298 | **≈ $0.51** |

  Metadata reads (21) and result polls (220–5,380) are not billed.
- **Hard caps.** Each command stops at its own `--max-submissions`, and the cap holds across restarts: the durable ledger counts every possibly billed submission. A lost answer is never re-sent automatically; you decide (`judge0_ledger reconcile|abandon`). Abandoning a run and starting again needs a **new** authorisation.
- **Exact commands**: `docs/JUDGE0_RUNNER.md`, section "QP-G94: the canary and the complete budget". Always use a **non-production** `--alias`. `manage.py`'s default database is production, and certification writes are refused there.

| # | Decision | Recommendation |
|---|---|---|
| B1 | Authorise **up to 298 billed submissions** (≈ $0.51 maximum) for the canary on a non-production database. Name the database: a Neon branch or a local copy. | Yes, after B2 |
| B2 | Authorise **one metadata check**: `runtime_identity --check`, 7 metadata GETs (about, config, five languages), **no submission, not billed**. It confirms the provider accepts the limits learner grading now always sends: 5.0 s CPU and 256,000 KB memory (GR-158). If the provider's maximum were lower, every learner submission would be rejected after deploy. | Yes, before any deploy |
| B3 | Who runs it: one operator account, three steps, about 20–40 minutes of wall time | Your choice |

## C. Settings (production, each needs its own "yes")

| # | Setting | Recommendation |
|---|---|---|
| C1 | `JUDGE0_CPU_TIME_LIMIT` / `JUDGE0_MEMORY_LIMIT` on Render | **Leave unset.** The code now applies 5.0 s / 256,000 KB everywhere. Set them only to change the policy, and then re-certify: limits are part of the runtime identity. |
| C2 | `SPARKLM_CANONICAL_SERVING` | Stays **OFF** (D6) until a language is Judge0-certified **and** you decide D6. |
| C3 | `SPARKLM_ELIGIBILITY_CACHE_TTL` | Leave unset (cache off). Turn on only if D6 is taken and profiling needs it. |
| C4 | `SPARKLM_OPERATOR_IDENTITY` | Stays **OFF** until per-person logins exist (`docs/OPERATOR_IDENTITY.md` §4). It also needs the settings change GR-156 first. |

## D. People: three distinct reviewers (GR-153, your policy)

| # | Item | What you do |
|---|---|---|
| D1 | Technical reviewer, educational reviewer and approver must be **three different accounts** for every canonical question. This is enforced in code; it is refused, never weakened. | Name three people (staff accounts) before the first canonical question is approved. |
| D2 | After publication, an educational REJECT means manual withdrawal (your decision) | Nothing. |

## E. Production steps: prepared, not authorised (each needs its own "yes")

In order. Details are in `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md` and the QP-G93 runbook.

1. Neon **branch** rehearsal of migrations 0055–0068: lock timings, and the two new QP-G94 migrations (0067 lock function, 0068 ledger).
2. Roles and grants (`docs/PRODUCTION_ROLES_AND_GRANTS.md`): new certify, version, educate and activate roles, plus the ledger-operator list. Applied by the database owner on the branch first.
3. Settings change for operator aliases and per-person logins (GR-156). This is engineering work and needs your go-ahead.
4. Code gates for the four writers that still refuse production outright (GR-155). This is engineering work.
5. Push/merge of the release branch. Render auto-deploys **and auto-migrates**: take a Neon point-in-time restore point first.
6. Read-only historical census (GR-97). This needs a production read authorisation.
7. Legacy approval cutover (`docs/LEGACY_APPROVAL_CUTOVER.md`): re-review on exact versions. Nothing is rewritten.
8. Operator identity switch-on (GR-106/GR-134).
9. Canonical activation in production: only after a language is Judge0-certified and a question has its three-person approval.

## F. Research (no data collection is authorised)

| # | Decision | Recommendation |
|---|---|---|
| F1 | Consent and governance framework before **any** learner study (GR-164). The 5 existing learners were not consented for research. | Decide before any study; nothing is collected now. |
| F2 | Pre-register the certification α before seeing the supply curve (GR-163) | Yes, when the research track starts |
| F3 | Accept the research validation plan as the plan, with no learning-gain claims until it is run | Yes |

## G. Not needed from you

- No new Judge0 key and no plan change: BASIC pay-per-use works. A negative "remaining" is normal; only HTTP 429 means exhausted.
- No Gemini rotation: it is done.
- No decision on the review findings: all 10 were handled locally (9 fixed, 1 accepted and documented). See the readiness report.
