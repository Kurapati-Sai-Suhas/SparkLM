# QP-G96 Agent A report (real Judge0 certification preparation)

Status: DONE (preparation). No Judge0 request of any kind made by Agent A.

## Log
- Read COMMON_RULES.md. Worktree wt-qpg96 at 2189221.
- Read canary script, its tests, QPG95_CANARY_EXECUTION_PLAN.md, runtime_identity, judge0_certification, certify_language, oracle_execute, quality_gate, _question_trust.canonical_runner, execution_config.
- Postgres: 5432 PG15.4, 5433 PG17.12, 5434 PG17.11 reachable. Shell carries no JUDGE0_*/SPARKLM_*/RENDER*/PG*/proxy vars.
- NAME_PATTERN check: `learnlm_g96_canary_rehearsal` and `test_learnlm_g96_a_canary` BOTH fail the pattern (it requires `learnlm_g95_`). Using `learnlm_g95_g96a_canary_rehearsal` (namespace `g96a_`), which matches and is not `learnlm_g95_canary`.
- wt-qpg96 has no `.env` (only .env.example); the original checkout has `LearnLM/backend/LearnLM/.env` (not read).

## Task 3 rehearsal: DONE (TESTED LOCALLY, no network)
DB `learnlm_g95_g96a_canary_rehearsal` (PG 15.4, 127.0.0.1:5432), run dir `scratchpad/g96/canary_rehearsal/learnlm_g95_g96a_canary_rehearsal`. Raw output: `scratchpad/g96/canary_rehearsal/prepare.json`, `plan.json`.
- prepare exit 0: question 1000000 (DRAFT), version 2, 4 accounts, refs python..cpp ids 1..5 APPROVED+active, mutant copy sha256 979899e86c99be0601a75812f39d181298a0976baa9a602850bb1de55962705f; blanked_environment [].
- plan exit 0, "PLAN OK - no request made, nothing written": certify 5 x 36 (ROUND_TRIP 12 + STARTER/NEGATIVE 12 + REFERENCE 12), cap 40, polls 36..720, 3 metadata each; oracle 24/cap 28 dry run PENDING (no python runtime observed); gate worst 65 / expected 16 / cap 70, STRUCTURAL OK; budget expected 220 ($0.37), worst 269 ($0.46), caps 298 ($0.51), ceiling 298; exposure 0.
- Underlying commands all carry `--alias canary` and exact caps 40/28/70; certify `--deadline-seconds 900 --record`; gate `--record --confirm`.

## Owner decision relayed by coordinator (mid-task)
Both Judge0 steps authorised; LEAD runs them via a hidden-key loader. Agent A still makes NO Judge0 request.

## Task 1 audit: findings (patches follow in section "Patches")
Confirmed OK [code read + rehearsal]: caps 40/28/70 and CAMPAIGN_CEILING 298 (=5*40+28+70); two-key gate (phrase "QP-G95 canary 298" AND SPARKLM_CANARY_LIVE=1, checked in check_arguments before env isolation and again in cmd_execute); NetworkGuard (getaddrinfo refuses non-allowed names before DNS; connect/connect_ex refuse addresses not resolved from an allowed name; execute allows exactly urlparse(config.base_url).hostname after host_problems passes); resume-only (unfinished run => plain execute refused with exact --resume; resume must name an UNFINISHED run of same purpose/version/language; ledger.resume re-checks budget/plan/observed digest; ABANDONED needs new authorisation; never decides itself); runtime identity exact-match via identity_problems (EXPECTED_RUNTIMES python 92 "Python (3.11.2)", javascript 63 "JavaScript (Node.js 12.14.0)", java 62 "Java (OpenJDK 13.0.1)", c 50 "C (GCC 9.2.0)", cpp 54 "C++ (GCC 9.2.0)"); default limits 5.0 / 256000; D-02 fail-closed in BOTH runtime_identity (lines 83-96) and runner identity_problems (non-numeric/absent max => problem). oracle/gate re-observe (GR-147) before any POST.

Defects:
- A-1 MEDIUM (code): `execute` does not pin the target to RapidAPI CE or the limits to 5.0/256000. host_problems ALLOWS a self-hosted JUDGE0_URL, and judge0_limits() honours JUDGE0_CPU_TIME_LIMIT/JUDGE0_MEMORY_LIMIT from the shell. A stray shell variable would certify the canary on another provider or another limits identity, still labelled "LIVE Judge0 (requests)", and the network guard would allow that host. Fix: refuse unless provider==judge0-rapidapi, host==judge0-ce.p.rapidapi.com and limits==defaults.
- A-2 LOW (code): a stage whose command fails with a non-INCOMPLETE CommandError AFTER its ledger run opened (e.g. certify `_write` "refusing to record (nothing recorded; the ledger keeps the results)", gate GR-132 refusal) is classified REFUSED; main prints "REFUSED by a guard - nothing written past this point" (false: billed submissions + an UNFINISHED run exist) and no resume command. Fix: reclassify to INCOMPLETE when this stage left an UNFINISHED run.
- A-3 MEDIUM (docs): QPG95_CANARY_EXECUTION_PLAN.md and the QP-G95 owner checklist say `export JUDGE0_API_KEY=...` typed in the shell: Git Bash writes it to ~/.bash_history (PowerShell PSReadLine history likewise). Superseded by the loader (task 2) or `read -rs`.
- A-4 MEDIUM (docs/tooling): the only documented metadata check is `python manage.py runtime_identity --check --alias <NON-PROD-ALIAS>` (QPG94 preflight §2). manage.py is forbidden (default alias = production Neon, loads .env); `--alias` is ignored without --record; and no network allow-list applies. Fix: a `metadata` subcommand in the canary script (patch).
- A-5 LOW (docs): plan/docs say "Run from wt-qpg95" and print bare `python`; use wt-qpg96 and the venv python.
Observations (no patch now): O-1 provider GETs follow redirects carrying X-RapidAPI-Key (requests strips only Authorization) - harmless inside the canary guard, relevant to any unguarded runner; O-2 `runtime_identity --record` still refuses only on "exceeds", not on D-02 UNVERIFIED (unchanged by design, D_review); not used here.

## Patches (for the LEAD to apply; Agent A did not edit the script)
File: `scratchpad/g96/patch/QPG96_A_canary_hardening.patch` (sha256 963a0e5c75fc0339c5daa15cdea29fb445e8a99036e8e2bf372ef0f482f875ad). Apply from wt-qpg96 root: `git apply scratchpad/.../QPG96_A_canary_hardening.patch` (`git apply --check` OK on 2189221). CRLF preserved; new test file CRLF. Then `git add -N backend/LearnLM/groups/test_qpg96_canary_hardening.py`.
Contents:
- A-1: new `live_judge0_config()` (host_problems + provider must be judge0-rapidapi + host must be judge0-ce.p.rapidapi.com + judge0_limits() == default_judge0_limits(); ExecutionConfigError -> Refused). Used by `main` (before the guard allow-list) and `cmd_execute` (replaces the bare host_problems check).
- A-2: in `cmd_execute`, `REFUSED` + this stage's ledger run UNFINISHED => `INCOMPLETE` (exit 4, resume line printed).
- A-4: new `metadata` subcommand: `LIVE_COMMANDS = ("execute", "metadata")`; phrase `--owner-authorized-metadata "QP-G96 unbilled metadata check"` + SPARKLM_CANARY_LIVE=1 (the campaign phrase does not authorise it); verify_campaign_target; live_judge0_config; `runtime_identity --check --json <run_dir>/runtime_identity_check.json` (never --record); output captured even on NO-GO; journal entry; NO-GO => Refused (exit 2).
- New `groups/test_qpg96_canary_hardening.py` (13 tests).
Validation (TESTED LOCALLY, FakeJudge0, PG 15 on 5432, DB test_learnlm_g96_a_patch): temporary wrapper loaded the PATCHED copy in place of the script and ran the 13 new tests + all 29 QP-G95 canary tests: **42 passed**. Negative control against the UNPATCHED script: 12 of 13 new tests fail (the 13th, an out-of-bounds CPU value, was already refused by certify_language). Temporary wrapper files deleted; worktree untouched by Agent A apart from nothing (git status shows only Agent C's files).

## Task 2: key handling / hidden-key loader (design + sketch TESTED LOCALLY with a DUMMY key only)
Sketch: `scratchpad/g96/loader/judge0_key_loader.py` (not in the repo; the lead reviews/owns it). Never run against the real .env by Agent A.
Design rules:
1. Source: ONLY `<Project1683>/LearnLM/backend/LearnLM/.env`. The lead never Reads/cats/greps that file; only the loader process opens it.
2. Parse by hand (no python-dotenv, no `source`): look only at lines whose name is exactly JUDGE0_API_KEY (`export` and quotes tolerated); other lines' values are never kept. 0 definitions, >1 definitions or empty => refuse, message names line numbers only.
3. Output about the key: `JUDGE0_API_KEY: present; format class: alphanumeric, 40-64 chars (RapidAPI-key shaped)` (or ABSENT / EMPTY / UNEXPECTED SHAPE / CONTAINS WHITESPACE). No length, prefix, suffix or hash. Non-RapidAPI-shaped => refuse.
4. Child: `subprocess.run([venv python, scripts/qpg95_canary_campaign.py, <subcommand + args>], env=..., shell=False, cwd=wt-qpg96/backend/LearnLM)`; key ONLY in the child environment, never argv (Windows process listings show command lines). Child env = parent env minus every `JUDGE0_*` (strips stray URL/host/limits, complements A-1) plus JUDGE0_API_KEY; production markers refuse. SPARKLM_CANARY_LIVE=1 and the owner phrase stay explicit in the lead's command (the loader does not add them).
5. Allow-list: only the canary script; only `metadata`, `execute` (and `plan`/`status` for a plumbing dry run). `decide` needs no key and runs without the loader.
6. Child stdout/stderr captured and scanned for the key (raw and URL-quoted): replaced by [REDACTED] and exit 70 "KEY APPEARED IN OUTPUT - STOP AND REPORT".
7. Nothing written to disk by the loader; the canary run dir holds the JSON evidence (no key).
Dummy-key tests (TESTED LOCALLY, no network): `status` via loader exit 0, key presence/format printed, child blanked the key for a non-live subcommand (`blanked_environment: ["JUDGE0_API_KEY"]`), the dummy key, the dummy Gemini/password values and the dummy JUDGE0_URL did not appear in output (0 matches); parent JUDGE0_CPU_TIME_LIMIT stripped; duplicate => refused; absent => refused; `decide` => refused; redact() replaces and flags.
Comparison: owner-runs-it: key typed by owner (Git Bash `export KEY=...` lands in ~/.bash_history; must use `read -rs JUDGE0_API_KEY; export JUDGE0_API_KEY`), lead sees nothing, but 8+ commands, stops and resumes are the owner's to execute and relay. Lead-with-loader: key never in chat/argv/history/tool output, the reviewed commands and stop rules are applied exactly, evidence captured directly; residual risks: the agent has file access to .env in principle (policy, not technical), and a child-process leak (backstopped by redaction + exit 70). RECOMMENDATION: lead-with-loader (now owner-authorised), after (a) applying the A-1/A-2/A-4 patch, (b) a loader plumbing run with `plan` on the real .env (no network, prints presence/format only), then metadata, then the canary.

## Patch revision (supersedes the sha above)
- A-1b (MEDIUM, same family): `JUDGE0_PYTHON_LANGUAGE_ID=71` switches python to id 71 = "Python (3.8.1)", which is ALSO in EXPECTED_RUNTIMES, so identity checks PASS and the canary would certify a runtime grading does not use. Patch adds `CANARY_LANGUAGE_IDS = {python 92, java 62, cpp 54, c 50, javascript 63}` checked in `live_judge0_config()` against `languages.REGISTRY`. (Loader strips all JUDGE0_* anyway.)
- New patch sha256 **0f7545e93c676d1f0e8d2561c0dea1b04a9d9ce07603ec090f0a4472577df5fd** (441 lines), `git apply --check` OK. 14 new tests.
- Re-validation (TESTED LOCALLY): patched copy, 14 new + 29 QP-G95 canary tests: **43 passed, 1 skipped** (opt-in e2e). Negative control on the unpatched script: **13 of 14 new tests fail**. pyflakes: script clean; test file only the usual fixture-import false positives. Temporary wrappers deleted.

## Tasks 4+5: DONE (DOCUMENTED ONLY)
`wt-qpg96/docs/release/SPARKLM_QPG96_REAL_CERTIFICATION_PREP.md` (new, CRLF, no BOM, no personal paths): authorisations + exact phrases, audit/defects table, key handling (Option L loader vs Option O `read -rs`), rehearsal numbers, metadata runbook (7 GETs in REGISTRY order /about, /config_info, /languages/92,62,54,50,63; alias reasoning: `--alias` is read only under --record, and inside the canary script `default`=`canary`=local marked DB; expected GO lines incl. `limits sent` / `provider max`; NO-GO lines incl. the D-02 "UNVERIFIED (GR-158)" refusal; fallback without A-4 = first 3 GETs of certify python, never manage.py), step-by-step commands via the loader with evidence files under `$RUN/evidence/`, stop/abort/resume rules, results template with labels.
Not created: `learnlm_g95_canary` (reserved). Created: local DB `learnlm_g95_g96a_canary_rehearsal` (5432) and test DB `test_learnlm_g96_a_patch` (pytest). Nothing dropped.
Files: doc above (only worktree change by Agent A); scratchpad: patch/QPG96_A_canary_hardening.patch, patch/{a,b}/, loader/judge0_key_loader.py (+ dummy .env fixtures), canary_rehearsal/{prepare,plan}.json.
