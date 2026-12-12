# SparkLM — Owner Action Checklist (December 2026)

Everything below needs **you**. The engineering work is done locally; none of these steps has been taken for you. Ordered by priority. Never paste a key, password or token into a chat.

## A. Do now (security)

| # | Action | Why | Where | How to confirm |
|---|---|---|---|---|
| 1 | **Rotate the Gemini API key** that is still reachable in the public Git history, then update it in Render and your local env file | Anyone can copy a key from public history; deleting it from history does not make it safe — only rotating it does (GR-143, Critical) | Google AI Studio → API keys (or Google Cloud console → Credentials) | The old key shows as deleted/disabled; tell me "rotated" with the date |

## B. Decisions that unblock the release

| # | Decision | Options | Recommendation |
|---|---|---|---|
| 2 | **Activation writer** (GR-144) | (a) authorize building an `activate_version` command (reviewed, append-only, operator-identity-checked); (b) keep canonical questions un-promotable for now | (a) — without it no canonical question can ever become trusted |
| 3 | **Judge0 certification campaign** | Authorize exactly **180 billed submissions** (36 per language × 5) + up to 180 reserve for one re-run (≈ $0.31, ≈ $0.61 worst case), run on a non-production database first | Authorize after #2 and #4 |
| 4 | **Judge0 limits on production** (GR-145) | Set `JUDGE0_CPU_TIME_LIMIT=5` and `JUDGE0_MEMORY_LIMIT=256000` on Render so grading and certification use the same runtime identity | Yes |
| 5 | Confirm Phase 5 defaults D1–D7 | D1 strict re-approval · D2 reference parity per language · D3 stand-in test-DB only · D4 educational ACCEPT required · D5 JS int64 unsupported · D6 certified-only serving deferred · D7 names | Confirm as is |
| 6 | Post-publication educational REJECT (GR-137) | manual withdrawal (today) vs automatic | Keep manual |
| 7 | May the educational reviewer also be the technical reviewer? (GR-153) | allow (today) / forbid | Forbid, if you have three reviewers |

## C. Production steps (each needs its own "yes")

Follow `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md` in order:

8. Neon **branch** rehearsal of migrations 0055–0066 (read lock timings on the partitioned submissions table).
9. Roles and grants (incl. new certification, version-writer and educational-review roles).
10. Push/merge of the release branch → Render auto-deploys **and auto-migrates** (take a Neon PITR point first).
11. Read-only historical census (GR-97).
12. GR-115 cutover for in-flight questions (re-review on exact versions; nothing rewritten).
13. GR-106 operator identity activation (per-person logins).
14. Keep `SPARKLM_CANONICAL_SERVING` **OFF** until D6 is decided and a language is Judge0-certified.

## D. Not needed from you

- No plan change on RapidAPI: BASIC pay-per-use works (a negative "remaining" is normal).
- No new key for Judge0: the rotated key worked in the live smoke test (5/5 Accepted).
