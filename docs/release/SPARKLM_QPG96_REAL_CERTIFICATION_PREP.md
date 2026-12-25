# SparkLM QP-G96: real Judge0 certification, preparation (Agent A)

Date: 2026-12-19. Branch `qp/g96-real-certification-release` (base `2189221`).

Evidence labels used here: TESTED LOCALLY · MOCKED · LIVE JUDGE0 · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

> **Agent A made no Judge0 request of any kind.** Everything below that mentions Judge0 is DOCUMENTED ONLY or MOCKED (FakeJudge0) until the lead runs it.

## 0. What this is, and what it is not

- **What it is.** The first live run of the QP-G95 canary: the `countMatches` question (12 cases, 5 references, 5 reviewed mutants) on Judge0 CE (`judge0-ce.p.rapidapi.com`). It has two steps:
  1. the unbilled metadata check (`runtime_identity --check`);
  2. the campaign: certify 5 languages, then the canonical Oracle (python), then the quality gate.
- **Where the evidence goes.** Everything is recorded in a **LOCAL, NON-PRODUCTION** database, `learnlm_g95_canary` on loopback Postgres, and in a local run directory.
- **What it is not.**
  - It is **NOT production certification**.
  - It writes nothing to Neon or production.
  - It makes no production question eligible.
  - `SPARKLM_CANONICAL_SERVING`, `SPARKLM_OPERATOR_IDENTITY` and `SPARKLM_ELIGIBILITY_CACHE_TTL` stay OFF or unset.
- **How to label the results.**
  - The provider facts it observes (runtimes, maxima, spend) are **LIVE JUDGE0**.
  - The records it writes are local only. Never call them NEON BRANCH or PRODUCTION.

## 1. Authorisations

| Step | Owner phrase (exact) | Script switch | Cost |
|---|---|---|---|
| Metadata check | "Authorise the unbilled Judge0 metadata check" | `--owner-authorized-metadata "QP-G96 unbilled metadata check"` + `SPARKLM_CANARY_LIVE=1` (patch A-4) | 7 GETs, 0 submissions, unbilled |
| Canary | "Authorise the QP-G95 canary, maximum 298 submissions" | `--owner-authorized-campaign "QP-G95 canary 298"` + `SPARKLM_CANARY_LIVE=1` | at most 298 possibly-billed submissions (about $0.51). Expected 220 ($0.37). Worst-case plan 269 ($0.46). |

- **Status of both authorisations.** The coordinator relayed on 2026-12-19 that the owner authorised **both** steps and chose to have the **lead** run them with the hidden-key loader (§3). The lead copies the owner's exact words into §8.
- **Not authorised by either phrase.** Each of these needs a new owner decision:
  - `--accept-identity-change`;
  - `runtime_identity --record`;
  - any run after an ABANDONED run;
  - any spend beyond 298;
  - anything on Neon or production.

## 2. Audit of the canary tool (task 1)

**Confirmed by code reading and by the local rehearsal (§4).**

- **Caps.** The caps are exactly `certify 40`, `oracle 28` and `gate 70`. `CAMPAIGN_CEILING = 5*40 + 28 + 70 = 298`.
- **Ceiling check before every stage.** The exposure is everything possibly billed, plus the unspent budget of every UNFINISHED run. A completed run releases its reserve.
- **Two-key live gate.** Both the phrase and `SPARKLM_CANARY_LIVE=1` are required. They are checked twice: in `check_arguments`, before the environment is isolated, and again in `cmd_execute`.
- **Network allow-list.** `NetworkGuard` refuses name resolution for any host that is neither loopback nor allowed, before any DNS query. A `connect` succeeds only to addresses resolved from an allowed name.
  - `execute` allows exactly `urlparse(JUDGE0 base_url).hostname`, and only after `host_problems` passes.
  - libpq connects outside Python, so the argument guard pins it to loopback. Each connection's real `hostaddr` is re-checked.
  - The guard also blocks a redirect to another host. That matters because the provider's GETs follow redirects, and `requests` strips only `Authorization`, not `X-RapidAPI-Key` (observation O-1).
- **Recovery is resume-only.**
  - With an UNFINISHED run, a plain `execute` is refused and prints the exact `--resume RUN_ID`.
  - `--resume` must name an UNFINISHED run of the same purpose, version and language.
  - The ledger re-checks the budget, the plan and the observed digest.
  - An ABANDONED run requires a new authorisation.
  - The script never reconciles or abandons on its own; that is `decide`, with `--confirm`.
- **Runtime identity is an exact match.** It is checked against `EXPECTED_RUNTIMES`:

  | Language | Judge0 id | Expected runtime |
  |---|---|---|
  | python | 92 | `Python (3.11.2)` |
  | javascript | 63 | `JavaScript (Node.js 12.14.0)` |
  | java | 62 | `Java (OpenJDK 13.0.1)` |
  | c | 50 | `C (GCC 9.2.0)` |
  | cpp | 54 | `C++ (GCC 9.2.0)` |

  The Oracle and the gate re-observe the runtime (GR-147) before their first POST.
- **Limits.** The defaults are `5.0` s and `256000` KB (`execution_config.default_judge0_limits`). They are sent explicitly on every submission.
- **D-02 fails closed** in both places:
  - `runtime_identity` (lines 83–96): an absent or non-numeric `max_*` gives "UNVERIFIED (GR-158)", and `--check` exits non-zero.
  - the runner's `identity_problems`: the same case refuses certification.

**Defects.** The fix is one patch for the lead: `scratchpad/g96/patch/QPG96_A_canary_hardening.patch`, sha256 `0f7545e93c676d1f0e8d2561c0dea1b04a9d9ce07603ec090f0a4472577df5fd`. Agent A did not edit the script.

| Id | Severity | Defect | Fix in the patch |
|---|---|---|---|
| A-1 | Medium | `execute` honours a shell `JUDGE0_URL` (`host_problems` allows a self-hosted URL) and shell `JUDGE0_CPU_TIME_LIMIT` / `JUDGE0_MEMORY_LIMIT`. The canary would then certify another provider or another limits identity, still labelled "LIVE Judge0 (requests)", and the guard would allow that host. | `live_judge0_config()` requires all of: provider `judge0-rapidapi`, host `judge0-ce.p.rapidapi.com`, and `judge0_limits() == default_judge0_limits()`. A config error becomes Refused. It is used by `main` and by `cmd_execute`. |
| A-1b | Medium | `JUDGE0_PYTHON_LANGUAGE_ID=71` selects `Python (3.8.1)`, which is **also** pinned in `EXPECTED_RUNTIMES`. Every identity check passes on a runtime that grading does not use. | `CANARY_LANGUAGE_IDS` = {python 92, java 62, cpp 54, c 50, javascript 63}, checked against `languages.REGISTRY`. |
| A-2 | Low | A command can refuse **after** its ledger run opened, for example certify's "refusing to record (nothing recorded; the ledger keeps the results)" or the gate's GR-132 refusal. That run is classified REFUSED. `main` then prints "nothing written past this point", which is false: submissions were billed and an UNFINISHED run holds its reserve. No resume line is printed. | If this stage's run is UNFINISHED, the outcome becomes `INCOMPLETE` (exit 4) and the resume line is printed. |
| A-3 | Medium (docs) | The QP-G95 plan and checklist say `export JUDGE0_API_KEY=...`. Typed in Git Bash, that line goes into `~/.bash_history`. | §3: use the loader, or `read -rs`. |
| A-4 | Medium (docs and tooling) | The only documented metadata check is `python manage.py runtime_identity --check --alias <NON-PROD-ALIAS>`. `manage.py` is forbidden: its default alias is production Neon, and it loads `.env`. `--alias` is ignored without `--record`. No network allow-list applies. | New `metadata` subcommand (§5). |
| A-5 | Low (docs) | The QP-G95 docs say "run from wt-qpg95" and print a bare `python`. | Use `wt-qpg96` and the venv Python (§6). |

**Observations, not changed here.**
- O-1: the redirects and `X-RapidAPI-Key` point described above.
- O-2: `runtime_identity --record` still refuses only on "exceeds", not on the D-02 UNVERIFIED case. This is by design (QP-G95 D_review), and `--record` is not used here.

**Patch validation.** TESTED LOCALLY, MOCKED (FakeJudge0, PG 15).
- With the patched copy loaded in place of the script, the 14 new tests (`groups/test_qpg96_canary_hardening.py`) and all 29 QP-G95 canary tests ran: **43 passed, 1 skipped** (the opt-in e2e test).
- Negative control, run against the unpatched script: 13 of the 14 new tests fail. The 14th, an out-of-bounds CPU value, was already refused downstream by `certify_language`.
- `git apply --check` is clean on `2189221`.

**To apply (lead):**

```
cd <Project1683>/wt-qpg96
git apply <scratchpad>/g96/patch/QPG96_A_canary_hardening.patch
git add -N backend/LearnLM/groups/test_qpg96_canary_hardening.py
cd backend/LearnLM && TEST_POSTGRES_DB=test_learnlm_g96_lead_canary "$PY" -m pytest -q -p no:cacheprovider --create-db \
    groups/test_qpg95_canary_campaign.py groups/test_qpg96_canary_hardening.py
```

## 3. Key handling (task 2)

**Rules.**
- The script never reads `.env`: `isolate_environment` replaces `python-dotenv` with a no-op before settings import.
- For `prepare`, `plan`, `status` and `decide` it blanks `JUDGE0_API_KEY`.
- Only `execute` keeps the key, and `metadata` too after patch A-4. The key comes from the process environment, and it is never printed.

### Option L (recommended; owner-authorised): the lead runs the steps with a hidden-key loader

There is a design sketch, which the lead reviews and owns: `<scratchpad>/g96/loader/judge0_key_loader.py`. It is **not** in the repository.

1. **The one source.** It reads only `<Project1683>/LearnLM/backend/LearnLM/.env` (the original checkout). The lead never Reads, cats or greps that file; only the loader process opens it.
2. **It extracts only one value.** It parses the file by hand: no python-dotenv, no `source`. It looks only at lines named exactly `JUDGE0_API_KEY` (an `export` prefix and quotes are tolerated), and it never keeps any other line's value.
   - It refuses if the name is absent, defined twice, or empty. Its messages give line numbers, never values.
3. **What it prints about the key.** Only `JUDGE0_API_KEY: present; format class: alphanumeric, 40-64 chars (RapidAPI-key shaped)`. It never prints the length, a prefix, a suffix or a hash. It refuses a key that is not RapidAPI-shaped.
4. **How the key reaches the script.** Through `subprocess.run([venv python, scripts/qpg95_canary_campaign.py, ...], env=..., shell=False)`.
   - The key is in the child's **environment only**, never in argv (Windows process listings show command lines).
   - The child environment is the parent's minus every `JUDGE0_*` variable, plus the key. This complements A-1 and A-1b.
   - It refuses if production markers (`RENDER*`, `DATABASE_URL`) are set.
5. **Allow-list.** Only the canary script, and only `metadata` and `execute` (plus `plan` and `status` for a plumbing check).
   - `decide` needs no key and runs without the loader.
   - `SPARKLM_CANARY_LIVE=1` and the owner phrase stay explicit in the lead's command. The loader never adds them.
6. **Output redaction.** The child's stdout and stderr are captured and scanned for the key, raw and URL-quoted. Any match is replaced by `[REDACTED]`, and the loader exits **70** with "KEY APPEARED IN OUTPUT - STOP AND REPORT".

**Tested.** TESTED LOCALLY with a **dummy** key and dummy `.env` files only; no network.
- `status` through the loader exited 0.
- It printed only presence and format.
- The child blanked the key for a non-live subcommand.
- The dummy key, a dummy Gemini value, a dummy password and a dummy `JUDGE0_URL` never appeared in the output (0 matches).
- A parent `JUDGE0_CPU_TIME_LIMIT` was stripped.
- A duplicate key, an absent key and the `decide` subcommand were all refused.
- Redaction worked and was flagged.

### Option O: the owner runs it

The owner types the key only into their own terminal, with history-safe input:

```
read -rs JUDGE0_API_KEY && export JUDGE0_API_KEY     # Git Bash: nothing echoed, nothing in history
unset JUDGE0_URL JUDGE0_API_HOST JUDGE0_CPU_TIME_LIMIT JUDGE0_MEMORY_LIMIT JUDGE0_PYTHON_LANGUAGE_ID
```

Never use `export JUDGE0_API_KEY=<value>`. The owner then runs §6 steps 4–7 without the loader prefix and sends back the outputs.

### Comparison

| | Option L (lead and loader) | Option O (owner) |
|---|---|---|
| Key in chat, argv or tool output | No: only the env and a redaction backstop | No |
| Key in shell history | No | Only if the owner uses `export KEY=...` |
| Correct commands and stop rules | Applied exactly, by the lead | Depends on the owner, across 8+ commands with resumes |
| Evidence capture | Direct, complete | Relayed by the owner |
| Residual risk | The agent technically has file access to `.env`; the policy is "never read it". A child leak is caught (exit 70). | Transcription errors; history leak if misused |

**Recommendation: Option L.** It is what the owner chose. Use it after the patch, with a `plan` plumbing run through the loader first (§6 step 3).

## 4. Local rehearsal (task 3)

**What was run.** TESTED LOCALLY, no network.
- The script's name pattern `^(test_)?learnlm_g95_([a-z0-9]{1,8}_)?canary[a-z0-9_]{0,30}$` rejects both suggested names (`learnlm_g96_canary_rehearsal`, `test_learnlm_g96_a_canary`).
- The rehearsal therefore used **`learnlm_g95_g96a_canary_rehearsal`** (PG 15.4, 127.0.0.1:5432), with the run directory under `scratchpad/g96/canary_rehearsal/`.
- `learnlm_g95_canary` was **not** created; it stays reserved for the real campaign.

**`prepare` (exit 0).**
- question `1000000` (DRAFT), version `2`;
- accounts `canary-author`, `canary-tech-reviewer`, `canary-edu-reviewer`, `canary-approver`;
- references python, javascript, java, c and cpp (ids 1–5), all APPROVED and active;
- mutant copy sha256 `979899e86c99be0601a75812f39d181298a0976baa9a602850bb1de55962705f`;
- `blanked_environment` `[]`.

**`plan` (exit 0): "PLAN OK - no request made, nothing written".**

| Stage | Planned | Cap | Detail |
|---|---|---|---|
| certify × 5 | 36 each (ROUND_TRIP 12 + STARTER_COMPILE/NEGATIVE_PROBE 12 + LANGUAGE_REFERENCE 12) | 40 | polls 36..720, 3 metadata GETs |
| oracle | 24 | 28 | Dry run: "PENDING until python is CERTIFIED on Judge0 … no runtime for python has been observed" |
| gate | 65 worst / 16 expected | 70 | "STRUCTURAL OK (no runner, no request)" |
| **Totals** | expected **220** ($0.37), worst **269** ($0.46), caps **298** ($0.51) | ceiling 298 | exposure now 0 |

**The underlying commands** that the rehearsal printed for version 2:
- `certify_language --version 2 --language L --operator canary-author --runner judge0 --max-submissions 40 --deadline-seconds 900 --record --alias canary` (× 5)
- `oracle_execute --version 2 --runner judge0 --execute --operator canary-author --max-submissions 28 --alias canary`
- `quality_gate --version 2 --spec <RUN>/qpg95_countmatches_mutants_python.json --operator canary-author --runner judge0 --record --confirm --max-submissions 70 --alias canary`

The version id **in the real database will differ**: take it from the real `plan`. Raw outputs are in `scratchpad/g96/canary_rehearsal/{prepare,plan}.json`.

## 5. Metadata-check runbook (task 4)

**What it is.** `runtime_identity --check`, run through the patched canary script's `metadata` subcommand. It needs patch A-4.

**Seven GETs, no POST, no poll.**
1. `/about`
2. `/config_info`
3. `/languages/92` (python)
4. `/languages/62` (java)
5. `/languages/54` (cpp)
6. `/languages/50` (c)
7. `/languages/63` (javascript)

If `/about` or `/config_info` fails, the command stops after 1 or 2 GETs.

**Which database alias, and why it records nothing.**
- `runtime_identity --alias` defaults to `default`, and the alias is read **only** under `--record` (`_certified_changes`, `_record`).
- Without `--record` the command makes no database query and writes nothing. Its only output is stdout and the `--json` file.
- Inside the canary script, `default` and `canary` are both re-pointed at the local, marked canary database, and `verify_campaign_target` proves it. So even a stray query could only reach that local database, never production.
- `manage.py` is never used.
- The patch test asserts zero new `RuntimeIdentity` and `RuntimeObservation` rows, and 0 POSTs.

**The command** (Option L; run after §6 steps 1–3):

```
SPARKLM_CANARY_LIVE=1 "$PY" "$LOADER" --env-file "$ENVFILE" --backend . --python "$PY" -- \
    metadata --db $DB --run-dir "$RUN" --owner-authorized-metadata "QP-G96 unbilled metadata check" \
    > "$RUN/evidence/04_metadata.txt"; echo "exit=$?" >> "$RUN/evidence/04_metadata.txt"
```

**GO.** Exit 0, `"verdict": "GO"`, and the output (`result.output`) shows:

```
RUNTIME IDENTITY (metadata only)
  provider        judge0-rapidapi
  host            judge0-ce.p.rapidapi.com
  version         '<provider version>'
  result mode     poll (provider enable_wait_result=<value>)
  limits sent     {'cpu_time_limit': 5.0, 'memory_limit': 256000}
  provider max    cpu=<number >= 5.0> memory=<number >= 256000>
  python      id=92   Python (3.11.2)            ...
  java        id=62   Java (OpenJDK 13.0.1)      ...
  cpp         id=54   C++ (GCC 9.2.0)            ...
  c           id=50   C (GCC 9.2.0)              ...
  javascript  id=63   JavaScript (Node.js 12.14.0) ...
  wrote           <RUN>/runtime_identity_check.json
```

A GO output has **no** line starting with `  !`.

**NO-GO.** Exit 2 with `metadata check NO-GO`. Each case below means **do not start the canary; report**.

| Output | Meaning |
|---|---|
| `! cpu_time_limit=5.0 exceeds the provider's max_cpu_time_limit=X: every submission would be rejected` (same for memory) | Learner grading would fail after deploy (GR-158). |
| `! the provider does not report a numeric max_cpu_time_limit (None); whether it accepts cpu_time_limit=5.0 is UNVERIFIED (GR-158)` | **D-02 refusal.** The provider max line shows `None`. |
| `! <lang>: provider runs '<X>' for id <n>; policy expects '<expected>'` | Runtime drift. A runtime change is a deliberate certification event, not authorised here. |
| `! <lang>: metadata unavailable (...)`, or the error `provider metadata unavailable: ...` | 401/403 (key or subscription), 429, 5xx or timeout. |
| `Judge0 configuration refused (nothing sent)` | A-1 or A-1b refused before any request. Nothing was sent. |
| Loader exit 70 | The key appeared in the output. **Stop**; report without pasting the output. |

**Without patch A-4** (fallback; do **not** use `manage.py`): skip the separate check. The first live stage, `execute --stage certify --language python`, reads `/about`, `/config_info` and `/languages/92`. It refuses before its first POST on a runtime mismatch, on a limit above the maxima, or on the D-02 case. It reserves 40 of the 298 at that point, and it does not cover the other four languages' metadata.

## 6. Step by step (Git Bash, from the worktree)

```
cd <Project1683>/wt-qpg96/backend/LearnLM
PY=<Project1683>/LearnLM/backend/.venv/Scripts/python.exe
DB=learnlm_g95_canary                                  # reserved for this campaign
RUN="$HOME/sparklm_canary_runs/learnlm_g95_canary"     # durable; NOT the session scratchpad
ENVFILE=<Project1683>/LearnLM/backend/LearnLM/.env     # opened only by the loader
LOADER=<lead's reviewed loader path>
mkdir -p "$RUN/evidence"
```

0. **Apply the patch, then run the tests** (§2). Required before anything live.
1. **Prepare** (no network). Expect exit 0:

   ```
   "$PY" scripts/qpg95_canary_campaign.py prepare --db $DB --run-dir "$RUN" > "$RUN/evidence/01_prepare.json"
   ```

2. **Plan** (no network). Expect `PLAN OK`, 36/40 × 5, oracle 24/28, gate 65/70, totals 220/269/298, exposure 0:

   ```
   "$PY" scripts/qpg95_canary_campaign.py plan --db $DB --run-dir "$RUN" > "$RUN/evidence/02_plan.json"
   ```

3. **Loader plumbing** (no network). Expect the presence line, `PLAN OK` and `blanked_environment` containing `JUDGE0_API_KEY`:

   ```
   "$PY" "$LOADER" --env-file "$ENVFILE" --backend . --python "$PY" -- plan --db $DB --run-dir "$RUN" > "$RUN/evidence/03_loader_plan.txt"
   ```

4. **Metadata check:** §5. Continue only on GO.
5. **Canary**, one stage per command, in this order. Each stage re-checks the ceiling. Stop at the first non-zero exit.

   ```
   for L in python javascript java c cpp; do
     SPARKLM_CANARY_LIVE=1 "$PY" "$LOADER" --env-file "$ENVFILE" --backend . --python "$PY" -- \
       execute --db $DB --run-dir "$RUN" --stage certify --language $L \
       --owner-authorized-campaign "QP-G95 canary 298" > "$RUN/evidence/05_certify_$L.txt" || break
   done
   SPARKLM_CANARY_LIVE=1 "$PY" "$LOADER" --env-file "$ENVFILE" --backend . --python "$PY" -- \
     execute --db $DB --run-dir "$RUN" --stage oracle --owner-authorized-campaign "QP-G95 canary 298" > "$RUN/evidence/06_oracle.txt"
   SPARKLM_CANARY_LIVE=1 "$PY" "$LOADER" --env-file "$ENVFILE" --backend . --python "$PY" -- \
     execute --db $DB --run-dir "$RUN" --stage gate --owner-authorized-campaign "QP-G95 canary 298" > "$RUN/evidence/07_gate.txt"
   ```

6. **Status** (no network):

   ```
   "$PY" scripts/qpg95_canary_campaign.py status --db $DB --run-dir "$RUN" > "$RUN/evidence/08_status.json"
   ```

7. **Owner.** Read the RapidAPI dashboard's submission count for the campaign window and compare it with `possibly_billed`.

## 7. Stop, abort and resume rules

**Stop and report; do not improvise.**
- **Exit 4: INCOMPLETE, SAFE STOP or WRITE FAILED.**
  - Run **only** the printed `next.resume` command, unchanged, from the same `--run-dir`, through the loader.
  - On SAFE STOP (an UNKNOWN POST), the decision is the **owner's**: `decide --decision resubmit|abandon --reason "..." --confirm`. `decide` runs without the loader.
  - After patch A-2, a refusal that happens after the ledger opened also lands here.
- **Exit 2, refused before anything was sent.** This covers a runtime or identity mismatch, `refusing (nothing sent)`, 401/403/404/429/5xx, a host or configuration problem, or the ceiling. Stop.
- **A certification verdict of FAIL, an Oracle disagreement, or a gate verdict other than PASS.** The evidence is recorded locally. Do not re-run.
- **Any request for `--accept-identity-change`, or loader exit 70.** Stop.

**Abort the campaign** in any of these cases:
- the first stage refuses on runtime or limits;
- 401 or 403;
- 429;
- more than one SAFE STOP;
- exposure above 249 (220 + 29 reserve);
- any output showing a key, a token or a URL with a query string.

To abort, leave the database as it is: it is the evidence. Never drop it, and never start a new run in place of an unfinished one.

## 8. Evidence to capture, where it lives, and the results template

**Where it lives.** LOCAL ONLY:
- the PG database `learnlm_g95_canary` on 127.0.0.1:5432;
- `$RUN/`, which holds:
  - `evidence/*` (the command outputs, with exit codes);
  - `runtime_identity_check.json`;
  - `campaign_journal.jsonl`;
  - the mutant copy.

**What must never be stored there:** no key, no `.env`, no database dump.

**What this evidence is not:** NOT production certification, and NOT a Neon branch.

```
QP-G96 REAL CERTIFICATION RESULTS
Owner authorisations (exact words, date):  metadata: "..."   canary: "..."          [OWNER APPROVAL REQUIRED -> given?]
Patch A applied (commit/sha):                                                       [TESTED LOCALLY]
Loader plumbing (presence/format line only):                                        [TESTED LOCALLY]
Metadata check: verdict GO/NO-GO, provider version, limits sent, provider max cpu/memory,
  5 runtimes + ids, problems (verbatim)                                             [LIVE JUDGE0 | NOT RUN]
Certify python/javascript/java/c/cpp: outcome, verdict, ledger run, possibly_billed  [LIVE JUDGE0 | NOT RUN]
Oracle: outcome, agreeing cases n/12 x2, ledger run, possibly_billed                 [LIVE JUDGE0 | NOT RUN]
Gate: outcome, verdict, kills n/5, ledger run, possibly_billed (expected 16)         [LIVE JUDGE0 | NOT RUN]
Exposure (status): possibly_billed / reserved / ceiling 298; provenance labels       [LIVE JUDGE0 | NOT RUN]
RapidAPI dashboard count for the window vs possibly_billed                           [owner]
Stops / resumes / decisions (verbatim)                                               [...]
Where stored: LOCAL learnlm_g95_canary + $RUN   -- NOT production certification, NOT NEON BRANCH, NOT PRODUCTION
```
