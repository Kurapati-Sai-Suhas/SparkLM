# SparkLM — Owner Action Checklist (December 2026)

> **Updated 2026-12-18 (QP-G94).** The status column shows what changed since QP-G93. The current list of decisions and the campaign budget are in `SPARKLM_QPG94_OWNER_DECISION_AND_BUDGET_CHECKLIST.md`.

Everything below needs **you**. The engineering work is done locally; none of these steps has been taken for you. Ordered by priority. Never paste a key, password or token into a chat.

## A. Do now (security)

| # | Action | Why | Where | Status (2026-12-18) |
|---|---|---|---|---|
| 1 | **Rotate the Gemini API key** that is still reachable in the public Git history, then update it in Render and your local env file | Anyone can copy a key from public history. Deleting it from history does not make it safe; only rotating it does (GR-143, Critical). | Google AI Studio → API keys (or Google Cloud console → Credentials) | **COMPLETED — owner confirmed 2026-12-12.** Still to confirm: the old key is deleted in the console, and Render holds the new key. The local key is present and is not the exposed one (format check only). |

## B. Decisions that unblock the release

| # | Decision | Options | Status (2026-12-18) |
|---|---|---|---|
| 2 | **Activation writer** (GR-144) | (a) build `activate_version`; (b) keep canonical questions un-promotable | **Built and verified locally (QP-G94)**: dry run by default, append-only, operator identity checked, three-person chain re-proved. Not used on production. |
| 3 | **Judge0 certification campaign** | Authorize 180 billed submissions plus reserve | **Superseded.** The complete canary budget (certify 5 languages + Oracle + quality gate) is **298 maximum** billed submissions, about $0.51 (expected 220, about $0.37). See the QP-G94 checklist, B1. Not run. |
| 4 | **Judge0 limits on production** (GR-145) | Set `JUDGE0_CPU_TIME_LIMIT=5` / `JUDGE0_MEMORY_LIMIT=256000` on Render | **Superseded.** The code now applies 5.0 s / 256,000 KB by default everywhere; leave them unset. One unbilled metadata check (`runtime_identity --check`) must confirm the provider accepts them before deploy (GR-158). |
| 5 | Confirm Phase 5 defaults D1–D7 | D1 strict re-approval · D2 reference parity per language · D3 stand-in test-DB only · D4 educational ACCEPT required · D5 JS int64 unsupported · D6 certified-only serving deferred · D7 names | **Confirmed** (in force). |
| 6 | Post-publication educational REJECT (GR-137) | manual withdrawal (today) vs automatic | **Decided:** manual. |
| 7 | May the educational reviewer also be the technical reviewer? (GR-153) | allow / forbid | **Decided: forbid.** Three distinct people, enforced in code (QP-G94). |

## C. Production steps (each needs its own "yes")

Follow `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md` and `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md` in order. **None authorised yet.**

8. Neon **branch** rehearsal of migrations 0055–**0068** (read lock timings on the partitioned submissions table).
9. Roles and grants: the new certification, version-writer, educational-review and activation roles, plus the ledger-operator list.
10. Push/merge of the release branch. Render auto-deploys **and auto-migrates**: take a Neon PITR point first.
11. Read-only historical census (GR-97).
12. GR-115 cutover for in-flight questions (re-review on exact versions; nothing rewritten; `docs/LEGACY_APPROVAL_CUTOVER.md`).
13. GR-106 operator identity activation (per-person logins; `docs/OPERATOR_IDENTITY.md` §4).
14. Keep `SPARKLM_CANONICAL_SERVING` **OFF** until D6 is decided and a language is Judge0-certified.

## D. Not needed from you

- No plan change on RapidAPI: BASIC pay-per-use works (a negative "remaining" is normal).
- No new key for Judge0: the rotated key worked in the live smoke test (5/5 Accepted).
- No new Gemini rotation.
