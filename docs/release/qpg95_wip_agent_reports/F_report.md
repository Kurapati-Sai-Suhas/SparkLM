# QP-G95 Agent F — canary campaign tooling (report, incremental)

## Status
- [x] Read COMMON_RULES, JUDGE0_RUNNER.md (QP-G94 sections), the qpg92 rehearsal script, the qpg94 canary tests, FakeJudge0, and the certify/oracle/gate/ledger code.
- [x] Agent B's `canary` alias (CANARY_*) and `assert_non_production(databases)` now exist in `common/operator_aliases.py` and the settings. The script USES them; it defines no private alias.
- [x] `backend/LearnLM/scripts/qpg95_canary_campaign.py`: NEW, CRLF.
- [x] `backend/LearnLM/groups/test_qpg95_canary_campaign.py`: NEW, CRLF. 29 passed, 1 skipped (the opt-in E2E).
- [x] `docs/QPG95_CANARY_EXECUTION_PLAN.md`: NEW.
- [x] Mutation RED evidence (below).
- [x] Opt-in E2E run once: PASS.
- [ ] LEAD: `groups/question_writers.py` REGISTRY entry (below). Until it lands, `test_question_writer_guard.py::test_every_question_write_site_is_registered` FAILS (verified: 1 failed, 93 passed).
- [ ] LEAD: JUDGE0_RUNNER.md text (below). It is shared, so I did not edit it.

## Ownership confirmation (lead/owner instruction of 2026-12-18)
Files written: ONLY these three NEW files.
- `backend/LearnLM/scripts/qpg95_canary_campaign.py`
- `backend/LearnLM/groups/test_qpg95_canary_campaign.py`
- `docs/QPG95_CANARY_EXECUTION_PLAN.md`

They do NOT overlap:
- Agent A's files: `_preimage_ops.py`, `version_record_canonical.py`, `question_versions.py`, `certify_language.py`, `educational_review_record.py`, `judge0_ledger.py` and its command, `PRODUCTION_ROLES_AND_GRANTS.md`;
- Agent B's files: `settings.py`, `common/operator_aliases.py`, `.env.example`, `OPERATOR_IDENTITY.md`.

B's `canary` alias and `assert_non_production` are imported and used, not edited. A's `Ledger(..., tokens=False)` is used read-only, with a fallback for the pre-GR-159 signature.

`git add -N` was run on all three files. No commit, push, merge or stash. No live Judge0, no paid submission, no campaign executed, no Neon. Every Judge0 interaction is FakeJudge0 (patched `_http`) with the `requests` tripwire (autouse `no_network`).


## Design [CODE]
- `trust.resolve_operator` reads `default`; certify, oracle and gate write through `--alias`. Before the settings load, the script:
  - sets POSTGRES_* AND CANARY_* to the same verified local database;
  - blocks python-dotenv;
  - blanks every operator alias USER and the provider keys. The Judge0 key is kept only for `execute`, and only if the shell exported it.

  It then requires `aliases == {default, canary}`, B's `assert_non_production`, its own neondb, neon.tech and loopback checks, and the same `current_database()` plus the marker through BOTH live connections.
- The Oracle dry run needs a Judge0 runtime that is already certified, so `plan` reports it as PENDING before certification. The gate preview with `--runner judge0` BILLS (there is no dry run), so `plan` uses `quality_gate --structural-only` (no runner, no request) and computes 5 x (12+1) = 65 from the code.
- The script never drops a database (there is no `--fresh`); an existing name is refused.
- **Ceiling.** Exposure = Σ possibly_billed over every ledger run, plus Σ (max_submissions − possibly_billed) over UNFINISHED runs. A new stage needs exposure + cap ≤ 298; a resume adds 0.
- **Stage rules.**
  - An unfinished run of the stage means `execute` is refused and the exact `--resume` command is printed.
  - A COMPLETED stage is refused.
  - An ABANDONED stage is refused: a new run needs a new authorisation.
  - The Oracle needs CERTIFY python COMPLETED; the gate needs the ORACLE COMPLETED.
- **`decide`** is the owner's explicit `judge0_ledger reconcile|abandon --alias canary --confirm` through the same guards. It exists because the only other route is manage.py, whose default alias is production. It is never called automatically.
- **Provenance.** The journal `<run-dir>/campaign_journal.jsonl` records `LIVE Judge0 (requests)` when `j0._http is None`, and `INJECTED-HTTP (test/mock) - NOT Judge0 evidence` otherwise. `status` labels each run and each certification from it; anything else is UNATTRIBUTED. Stand-in rows are labelled LOCAL STAND-IN.
- **NetworkGuard.**
  - `getaddrinfo` of any non-loopback, non-allowed name is refused BEFORE DNS.
  - `connect` is allowed only to loopback, or to addresses resolved from an allowed name.
  - `execute` allows only the host of `judge0_config().base_url`, after `host_problems == []`.

## Tests [TEST]
`TEST_POSTGRES_DB=learnlm_g95_f_canary_pt` on PG15 5432: **29 passed, 1 skipped**, about 36 s.
- **Guards.** `main()` refuses neondb, a neon.tech host, a non-loopback host, a non-canary name, an injected name, and `execute` without the phrase. Each is refused with exit 2, with os.environ and dotenv untouched. Also refused: a RENDER or DATABASE_URL shell, and DJANGO_DEBUG=false.
- **Alias and marker refusals, with nothing written** (model-count snapshot):
  - a missing marker;
  - a canary alias at another name, at neondb, at neon.tech, or at another host;
  - default pointing elsewhere;
  - an extra alias.
- **NetworkGuard** refuses `example.invalid` (before DNS) and 203.0.113.5 (before connect); the originals are restored.
- **prepare + plan on the local DB.**
  - prepare: 4 distinct staff accounts with `@sparklm.invalid` e-mails, a DRAFT question, the version, 5 references via `reference_create`/`reference_review`, and the mutant copy with the question id. The shipped file still has question 0, and no answer-key temp file is left behind.
  - plan: wrote NOTHING (snapshot equal) and made 0 fake calls. It reported 36/40 x 5, Oracle 24/28 PENDING, gate 65/70 STRUCTURAL OK, totals 220/269/298, and $0.37/$0.46/$0.51.
- **execute refuses without both authorisations** (4 combinations, plus a wrong phrase), with 0 calls and nothing written.
- **The whole campaign on FakeJudge0** (all 5 toolchains present):
  - the order rules are refused first;
  - certify x5 = 180 POSTs, Oracle = 24, gate = 16;
  - total possibly_billed 220 (≤ 298), 0 reserved, 7 ledger runs COMPLETED;
  - every run and certification is labelled INJECTED-HTTP;
  - every command carries `--alias` and the exact cap.
- **Ceiling.**
  - ceiling 39: certify refused, 0 calls, nothing written;
  - ceiling 76: certify python completes (36);
  - ceiling 75: certify javascript refused (36 + 40 > 75);
  - ceiling 76: admissible.
- **Resume.**
  - a 503 outage on poll #5 gives Incomplete;
  - `next.resume` == the exact script command with `--resume RUN_ID` and the phrase;
  - a plain re-execute is refused and prints that command;
  - exposure = 40 (the unfinished run's budget is reserved);
  - `--resume` completes with 36 POSTs in total (nothing paid twice);
  - the journal shows INCOMPLETE then COMPLETED (resumed).
- **The owner commands** name `--alias canary` and the exact caps 40/28/70; the ceiling is 298.
- **Opt-in subprocess E2E** (`QPG95_CANARY_E2E_DB`): skipped by default, because it CREATES a database (and never drops it).

**In-process limitation [ASSUMPTION/TEST design].** Django cannot give pytest a second alias inside the test transaction. A shared wrapper keeps alias `default` and trips "Subqueries aren't allowed across different databases" in `judge0_ledger.unfinished_runs`. So the in-process runs use campaign alias = `default`. The `canary`-vs-`default` rules are tested at the mapping level, where they refuse before any connection is used. The real two-alias bootstrap is covered by the opt-in E2E only.

## RED evidence [TEST]
Each mutant was a one-line edit to the script. The whole file was run each time, then the script was restored byte-identical (cmp).

| Mutant | Result |
|---|---|
| M1 ceiling check removed | 1 failed (killed) |
| M2 SPARKLM_CANARY_LIVE check removed | 2 failed (killed) |
| M3 marker check removed | 1 failed (killed) |
| M4 unfinished-run reserve not counted | 1 failed (killed) |
| M5 a new run allowed over an unfinished one | 1 failed (killed) |
| M6 certify cap 40 -> 36 | 3 failed (killed) |
| M7 own same-database check removed | SURVIVES: redundant with B's `assert_non_production`, which refuses the same case first. Defence in depth, intentionally kept. |
| M8 Oracle-after-certification order removed | 1 failed (killed) |
| M9 neondb/neon.tech argument check removed | first SURVIVED (the name pattern and loopback rules refused anyway, with messages the test accepted). The needles were then tightened to the specific messages, and M9 now fails 2 (killed). |
| M10 network guard allows every address | 1 failed (killed) |

**Final run (PG15 5432, `TEST_POSTGRES_DB=learnlm_g95_f_canary_pt`):**
- default: 29 passed, 1 skipped;
- with `QPG95_CANARY_E2E_DB=test_learnlm_g95_f_canary_e2e`: **30 passed** (54 s).

**The E2E.** It runs `prepare`, `plan` and `status` in a fresh subprocess through the REAL bootstrap:
- `.env` blocked;
- POSTGRES_* and CANARY_* set to the same database;
- B's `canary` alias built from CANARY_* and checked by `assert_non_production`;
- a CREATE of the new database with the marker, then migrate, then the seed through `--alias canary`;
- the network guard on.

All three exit 0 and the plan is OK. The database `test_learnlm_g95_f_canary_e2e` was CREATED and LEFT IN PLACE (the script never drops). It is mine and the lead may drop it. A re-run of the E2E needs a new name.

## Proposed patch for a file I do not own (lead): `groups/question_writers.py`
The script makes ONE direct `Question.objects.using(alias).create(...)` (a DRAFT canary on the verified database), like the qpg92 rehearsal. Add it to `REGISTRY`, next to the qpg92 entry:

```python
    "scripts/qpg95_canary_campaign.py": Entry(
        SAFE_PIPELINE_WRITER,
        "QP-G95 Judge0 canary campaign: one non-production DRAFT canary "
        "question per campaign, only on a fresh, marker-commented, loopback "
        "learnlm_g95_*canary* database whose default and canary aliases are "
        "the same database; every later write is a gated command",
        ("check_arguments", "setup_django", "verify_campaign_target")),
```
`git add -N scripts/qpg95_canary_campaign.py` has been run, so until this entry lands `groups/test_question_writer_guard.py` flags the site.

## Residual risks
- No live run, and nothing sent. Every count is from FakeJudge0 and the code, and the provenance of the in-process runs is INJECTED-HTTP.
- `.env` is not read, so the owner must export JUDGE0_API_KEY. A shell `HTTPS_PROXY` makes the guard refuse the proxy host: fail closed, and the run is REFUSED before any POST.
- The guard is Python-level only. libpq is pinned to loopback by the argument checks.
- The journal is a local file. Deleting it makes runs show as UNATTRIBUTED, but it cannot make one look LIVE.
- B's `build_canary_alias` accepts any non-neon host. This script adds the loopback requirement on top.

## Proposed text for docs/JUDGE0_RUNNER.md (lead; shared file)
Append it after the "**Exact commands**" block of "QP-G94: the canary and the complete budget":

```
**QP-G95: the canary campaign tool.** `backend/LearnLM/scripts/qpg95_canary_campaign.py` runs the commands above for the owner, on a fresh LOCAL non-production database only (`learnlm_g95_canary`; `default` and the `canary` alias must be the same database, `assert_non_production`), without `manage.py` and without reading `.env`: `prepare` and `plan` (no network), `execute --stage certify|oracle|gate` (refused unless `--owner-authorized-campaign "QP-G95 canary 298"` AND `SPARKLM_CANARY_LIVE=1`; network only to the configured Judge0 host; exact caps 40/28/70 and `--alias canary`; a campaign ceiling of 298 over every ledger run, unfinished runs counted at their full budget), `status` and `decide` (the owner's explicit reconcile/abandon). On INCOMPLETE it prints the exact `--resume RUN_ID` command and never starts a new run. Its evidence is NOT production certification. Step by step: docs/QPG95_CANARY_EXECUTION_PLAN.md.
```
