# QP-G95 Judge0 canary: execution plan (owner)

Tool: `backend/LearnLM/scripts/qpg95_canary_campaign.py`. Tests: `backend/LearnLM/groups/test_qpg95_canary_campaign.py`. Budget source: `docs/JUDGE0_RUNNER.md`, the QP-G94 canary section.

## 0. What this campaign is, and what it is not

- **It is** one non-production run of the QP-G94 canary on the live Judge0 CE provider. The canary is `countMatches`, with 12 cases, 5 references and 5 reviewed mutants. It runs:
  - a certification in each of the 5 languages;
  - the canonical Oracle (python);
  - the quality gate.
- **Where the evidence goes.** All evidence is stored in a **LOCAL, NON-PRODUCTION database** (`learnlm_g95_canary` on your loopback Postgres) and in a local run directory.
- **It is NOT production certification.** It writes nothing to Neon. It makes **no production question eligible**, and `SPARKLM_CANONICAL_SERVING` stays OFF.
- **What it proves:**
  - the live runtimes and limits match `EXPECTED_RUNTIMES`;
  - the runner, the ledger and resume behave on the real provider as they do on the mock;
  - the real spend matches the plan.
- **Nothing has been sent yet.** Every number below comes from the code and from mocked runs (FakeJudge0).

## 1. Prerequisites: two separate owner authorisations

1. **(A) Unbilled metadata check.** This makes the 3 metadata GETs per stage: `/about`, `/config_info`, `/languages/{id}`. They are not billed. Every `execute` stage makes these reads before its first POST, so authorising (B) includes (A). Authorise (A) on its own if you want only the metadata check.
2. **(B) The campaign.** At most **298** possibly-billed submissions, which is **$0.51** at $0.0017 per submission. The expected spend is **220 ($0.37)**. The worst-case plan is **269 ($0.46)**. Your authorisation is the exact phrase `QP-G95 canary 298`, passed as `--owner-authorized-campaign "QP-G95 canary 298"`, **and** `SPARKLM_CANARY_LIVE=1` set in the shell. Both are required; either one alone is refused before anything happens.
3. **The Judge0 key.** Export `JUDGE0_API_KEY` in the shell (the rotated CE key). The script **never reads `.env`** and never prints the key. Leave `JUDGE0_API_HOST` and `JUDGE0_URL` unset (the default host is `judge0-ce.p.rapidapi.com`), or set them to that host.
4. **Local Postgres.** Docker PG at 127.0.0.1:5432, password `yourpassword` (or set `CANARY_PASSWORD`). The toolchains are not needed: execution happens on Judge0.
5. **Run from `wt-qpg95/backend/LearnLM`** with the project venv's `python`. **Never use `manage.py`**: its default alias is production.
6. **Shell markers.** The shell must not carry production markers (`RENDER*`, `DATABASE_URL`, `DJANGO_DEBUG=false`). The script refuses if it does.

**What the script enforces before any write.** It refuses unless all of these hold:
- the database name matches `^(test_)?learnlm_g95_([a-z0-9]{1,8}_)?canary[a-z0-9_]{0,30}$`; it is never `neondb` and never a `neon.tech` host;
- the host is loopback;
- the database carries the script's marker comment;
- `default` (POSTGRES_*) **and** `canary` (CANARY_*) resolve to that same database, and `common.operator_aliases.assert_non_production` passes;
- no operator alias exists.

Network is restricted at the Python level:
- `prepare`, `plan`, `status` and `decide`: loopback only;
- `execute`: loopback plus the configured Judge0 host only.

## 2. Step by step

`DB=learnlm_g95_canary` and `RUN=<a durable directory>`. If `--run-dir` is omitted, the run directory is `~/sparklm_canary_runs/<db>`. Use the same `--run-dir` for every step: it holds the mutant-file copy, which a gate resume must present byte-identical, and the provenance journal.

```
# 1. Prepare: no network. Creates a NEW database (an existing one is refused; nothing is ever dropped), migrates,
#    creates 4 local staff accounts (canary-author, canary-tech-reviewer, canary-edu-reviewer, canary-approver),
#    the DRAFT canary question, the canonical version, and the 5 references (reference_create + reference_review
#    submit/approve/activate). Writes the mutant copy with the question id.
python scripts/qpg95_canary_campaign.py prepare --db $DB --run-dir "$RUN"

# 2. Plan: no network, writes nothing. Prints the per-language plans (36 each, cap 40), the Oracle (24, cap 28;
#    its dry run says PENDING until python is certified), the gate (worst case 65, cap 70; structural check only,
#    because a Judge0 gate preview would BILL), the totals, the exact live commands and the stop conditions.
python scripts/qpg95_canary_campaign.py plan --db $DB --run-dir "$RUN"

# 3. Live: one stage per command, in this order. Each stage re-checks everything and the campaign ceiling.
export JUDGE0_API_KEY=...            # typed or pasted; never from .env
export SPARKLM_CANARY_LIVE=1
for L in python javascript java c cpp; do
  python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage certify --language $L \
      --owner-authorized-campaign "QP-G95 canary 298" || break
done
python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage oracle \
    --owner-authorized-campaign "QP-G95 canary 298"
python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage gate \
    --owner-authorized-campaign "QP-G95 canary 298"
unset SPARKLM_CANARY_LIVE JUDGE0_API_KEY

# 4. Status: no network.
python scripts/qpg95_canary_campaign.py status --db $DB --run-dir "$RUN"
```

**What each stage runs.** The script runs the management command below through `call_command`, never through `manage.py`. Every stage passes `--alias canary` and its exact cap.

| Stage | Command | `--max-submissions` | Planned / expected | Metadata GETs |
|---|---|---|---|---|
| certify L (x5) | `certify_language --version V --language L --operator canary-author --runner judge0 --max-submissions 40 --deadline-seconds 900 --record --alias canary` | 40 | 36 / 36 | 3 |
| oracle | `oracle_execute --version V --runner judge0 --execute --operator canary-author --max-submissions 28 --alias canary` | 28 | 24 / 24 | 3 |
| gate | `quality_gate --version V --spec $RUN/qpg95_countmatches_mutants_python.json --operator canary-author --runner judge0 --record --confirm --max-submissions 70 --alias canary` | 70 | 65 worst / 16 expected | 3 |
| **Total** | | **298** | **269 worst / 220 expected** | 21 |

Polls are not billed: 1 to 20 GETs per submission.

**Order.**
- The Oracle is refused until the python certification has COMPLETED.
- The gate is refused until the Oracle has COMPLETED.
- A COMPLETED stage is not run again.

**The campaign ceiling.** Before each stage, the script reads every ledger run in the database, without tokens. It computes the exposure: everything possibly billed, plus the unspent budget of each UNFINISHED run, which a resume could still spend. It refuses a new stage when exposure plus the stage's cap would exceed 298. A completed run releases its unused reserve.

## 3. Stop conditions (stop and report; do not improvise)

Stop in any of these cases:
- **A stage prints `INCOMPLETE`, `SAFE STOP` or `WRITE FAILED`** (exit code 4). Nothing was recorded for that stage. Follow §4.
- **A refusal (exit code 2) that names:**
  - a runtime or identity mismatch;
  - `refusing (nothing sent)`;
  - 401, 403, 404, 429 or 5xx;
  - a host problem.

  Nothing was sent, or nothing was recorded. Stop and report.
- **A certification verdict of `FAIL`, an Oracle case that disagrees, or a gate verdict other than PASS.** The evidence is recorded locally. Do not re-run; report.
- **Any request for `--accept-identity-change`.** It is not authorised.
- **The ceiling refusal.** Stop; a further run needs a new authorisation.

## 4. Resume and reconcile

The script never decides for you, and never starts a new run in place of an unfinished one.

- **INCOMPLETE with no UNKNOWN submission** (for example, a poll outage or a deadline). The output's `next.resume` is the exact command: the same `execute` line plus `--resume RUN_ID`. Run it unchanged, from the same `--run-dir`. Completed results are replayed, pending tokens are re-polled, and nothing is paid twice. A plain `execute` of that stage is refused and prints this command.
- **SAFE STOP: an UNKNOWN submission.** The POST was sent and its answer was lost. The output's `next.if_safe_stop` names the decision. It is yours:

  ```
  # treat each unknown POST as spent and lost (it stays counted); the next --resume may POST it again
  python scripts/qpg95_canary_campaign.py decide --db $DB --run-dir "$RUN" --run RUN_ID --decision resubmit --reason "..." --confirm
  # or close the run without evidence (a new run of that stage then needs a NEW authorisation)
  python scripts/qpg95_canary_campaign.py decide --db $DB --run-dir "$RUN" --run RUN_ID --decision abandon --reason "..." --confirm
  ```

  After `resubmit`, run the printed `--resume` command.
- **WRITE FAILED.** Every result is in the ledger. Run the printed `--resume`: it records the results with **0 new submissions**.

## 5. Abort criteria (end the campaign)

End the campaign in any of these cases:
- the first stage refuses on runtime or limits: Judge0 no longer serves the expected runtimes;
- 403 or 401: a key or subscription problem;
- 429: rate limiting on the pay-per-use plan is not expected;
- more than one SAFE STOP in the campaign;
- an exposure above 220 + 29 (the reserve);
- any output that shows a key, token or URL with a query string. This should be impossible. Stop and report it.

To abort, `unset SPARKLM_CANARY_LIVE JUDGE0_API_KEY`. Leave the database as it is; it is the evidence.

## 6. What to send back to the lead

- the JSON output of `plan` and of each `execute` stage (exit codes included); these hold no key and no token;
- the JSON of `status`: ledger runs with possibly-billed counts, exposure, and certification state per language. The provenance labels are `LIVE Judge0 (requests)`, `INJECTED-HTTP (test/mock)`, `LOCAL STAND-IN` and `UNATTRIBUTED`;
- `$RUN/campaign_journal.jsonl`;
- the RapidAPI dashboard's submission count for the campaign window, to compare with `possibly_billed`;
- any refusal or stop text, verbatim.

Do **not** send `.env`, the key, or a database dump.
