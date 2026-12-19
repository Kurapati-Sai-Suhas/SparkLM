# Judge0 certification runner (QP-G91, S12)

`certify_language --runner judge0` runs the cert-policy-1 probes on the
configured Judge0 deployment. The code is `backend/LearnLM/groups/judge0_certification.py`,
built on `groups/execution_provider.Judge0Provider`; there is no second Judge0
client. Statuses are classified by `groups/execution_status.classify_judge0`
(the unified QP-G89/U2a policy). Provider text is cleaned by
`groups/judge0_diagnostics.sanitize`. Time is bounded by
`groups/grading_deadline.Deadline`.

## Use

```
# 1. The plan: no request, no write
python manage.py certify_language --version 7 --language python \
    --operator alice --runner judge0 --plan-only

# 2. The run: an explicit submission budget that covers the plan
python manage.py certify_language --version 7 --language python \
    --operator alice --runner judge0 --max-submissions 36 --record
```

**The plan is printed before any request:**
- the submissions per probe:
  - ROUND_TRIP: one per case (function problems only);
  - STARTER_COMPILE / NEGATIVE_PROBE: one stub run per case;
  - LANGUAGE_REFERENCE: one per case when an approved, active reference exists in that language;
- the poll-request range: from 1 per submission up to `POLL_MAX_ATTEMPTS` (20) per submission. Polls are not billed submissions;
- the 3 metadata reads (`/about`, `/config_info`, `/languages/{id}`).

A 12-case question with a reference therefore needs **36 submissions per language**, plus 36 to 720 polls. `planned_submissions(version, language, spec)` returns the same numbers in code.

## Refused before any request

| Condition | Message names |
|---|---|
| Production database (GR-155, QP-G95) | `--runner judge0 --record/--resume`: refused unless the role is `learnlm_certify_rw` holding the full `CANONICAL_COMMAND_GRANTS['certify_language']` list and none of `CERTIFY_FORBIDDEN` (message `certify_language refused on production: ...`), before any request. `--runner local`: always refused on production (D3) |
| No `--max-submissions` (there is no default and no unlimited budget), or a value outside 1..500 | `S12 … --max-submissions` |
| Budget smaller than the planned submissions | `does not cover the planned N` |
| A RapidAPI host other than `judge0-ce.p.rapidapi.com` (e.g. Judge0 Extra CE, which answers 403: no subscription) | `Extra CE … 403` |
| RapidAPI base URL not https, or a base URL host other than `X-RapidAPI-Host` | `https` / `not the configured` |
| No key for the RapidAPI host | `JUDGE0_API_KEY` |
| Binding problems (unsupported language, stale generator) | `refusing to certify` |

**After the 3 metadata reads, and before any submission:**
- the provider's runtime for the language's id must equal `common.languages.EXPECTED_RUNTIMES` **exactly**: Python (3.11.2) / 92, JavaScript (Node.js 12.14.0) / 63, Java (OpenJDK 13.0.1) / 62, C (GCC 9.2.0) / 50, C++ (GCC 9.2.0) / 54. The ids come from `common/languages.py`;
- the fixed limits must be within the provider's `max_*` values.

A difference is printed, observed against expected, and nothing is recorded.

## While running

- **Mode:** `POST /submissions?base64_encoded=true&wait=false`, then `GET /submissions/{token}` until the result is terminal. The payload never carries `wait` or `expected_output`.
- **Limits:** on every submission, the one effective policy `common.execution_config.judge0_limits()` (GR-145): `cpu_time_limit` 5.0 and `memory_limit` 256000 unless overridden. Wall time and stack stay at the provider's defaults and are recorded as such in the RuntimeIdentity.
- **Deadline:** **one** shared deadline per run (`--deadline-seconds`, default 900, at most 3600). A submission is never started with less than 3 s left.
- **Polls:** at most 20 per submission, each bounded by what is left of the deadline.
- **Hard submission cap:** the runner counts every POST. When the budget is spent, it stops before the next POST and the run is INCOMPLETE.
- **Duplicate submissions:** once a POST returns a token, a retry of that execution re-polls the token; it is never POSTed again. A call after the execution *completed* is a new execution. The canonical Oracle runs each case twice on purpose, and replaying a result *within a run* would fake determinism. Across an interruption the durable ledger applies (GR-148): a resume replays exactly the executions the interrupted run completed, in the same order.
- **Headers:** `Content-Type`, `X-RapidAPI-Key` and `X-RapidAPI-Host` only. The key goes only to the configured CE host. A self-hosted `JUDGE0_URL` never receives it.
- **Rate headers:** on the pay-per-use BASIC plan, `X-RateLimit-Submissions-Limit: 0` and a **negative** remaining count are normal. They are never read as exhaustion. Only HTTP 429 is.

## Provider failures are never evidence

Anything `classify_judge0` does not attribute to the program **ends the run INCOMPLETE**:
- still queued or processing at the poll cap;
- status 4 (never requested, D2), 13, 14, or an unknown id;
- HTTP 401, 403, 404, 429 or 5xx;
- timeouts, malformed JSON, invalid base64.

No provider call is ever made inside a database transaction (QP-G94, GR-146; below). The evidence is written afterwards, in ONE short transaction, together with the runtime identity and the ledger's COMPLETED event. So an interrupted run writes **no evidence**:
- no FAIL header;
- no BLOCKED or "vacuous" NEGATIVE_PROBE row;
- no RuntimeIdentity or observation.

Only the execution ledger records what was spent (below). The command reports `INCOMPLETE — nothing recorded`, with the submission, poll and metadata counts, the ledger run id and how to resume it.

In the canonical Oracle, a Judge0 run the provider interrupted records **no OracleExecution row at all** (QP-G94; this corrects review E-08, which found that UNAVAILABLE/ERROR rows were written). Its completed executions stay in the ledger, and `--resume` replays them. With the local stand-in, a runner failure is still recorded as CASE_UNAVAILABLE (an ERROR row): never FAILED, never negative reference evidence (GR-121).

What callers may store is sanitized:
- the runner's verdicts carry no token;
- every provider text is sanitized: URLs, query strings, paths and token-like runs are removed;
- the run ledger holds only digests: source, stdin and token sha256 prefixes.

## The runtime identity

On a successful pre-check, the command records the content-addressed `RuntimeIdentity` from the metadata, plus one `RuntimeObservation` (METADATA_PROBE). The identity binds:
- provider and host;
- language and language id;
- the provider's runtime name and version;
- the limits: EXPLICIT for the fixed ones, PROVIDER_DEFAULT for the rest;
- the configuration digest.

`judge0_pairing_problems(runner, identity)` refuses:
- a Judge0 runner paired with the stand-in;
- another provider, host, language or id;
- a runtime that is not an exact policy match;
- limits other than the ones the runner sends;
- any non-Judge0, non-local callable paired with a Judge0 identity.

The limits are the ONE policy grading sends too (GR-145, below), so the identity a certification records is the identity a routine `runtime_identity --record` records.

## The host: one source of truth

`common/execution_config.DEFAULT_JUDGE0_HOST = "judge0-ce.p.rapidapi.com"` is the only default. `settings.py` holds no Judge0 constant, and `.env.example` names the same host. This is pinned by `common/test_execution_config.py` and by `test_qpg91_judge0_runner.py::test_the_host_has_one_source_of_truth_and_it_is_judge0_ce`.

QP-G90 §13 said `settings.py` and `.env.example` named Judge0 Extra CE. That came from the *historical* docstring in `execution_config.py`, which is now labelled as historical.

On 2026-12-11 the owner confirmed:
- the local configuration and Render both name `judge0-ce.p.rapidapi.com`;
- the RapidAPI account is subscribed to Judge0 CE only.

## QP-G94: one limits policy (GR-145)

`common/execution_config.judge0_limits()` is the only reader of `JUDGE0_CPU_TIME_LIMIT` and `JUDGE0_MEMORY_LIMIT`, and the only definition of the limits every Judge0 submission carries: learner grading (`coding_views._run_on_judge0` via `execution_contract.judge0_resource_limits()`), the legacy and canonical Oracle, the quality gate and certification.

| Variable | Unset | Accepted | Otherwise |
|---|---|---|---|
| `JUDGE0_CPU_TIME_LIMIT` | 5.0 s | a finite number in [0.1, 15] | refused before any request, naming the variable and the fix |
| `JUDGE0_MEMORY_LIMIT` | 256000 KB | a whole number of KB (ASCII digits) in [2048, 512000] | refused before any request |

- The defaults are the values the 2026-10-04 identity snapshot recorded as the CE deployment's own defaults, and the values every certification was bound to. **Learner grading now sends them explicitly** (before QP-G94 it sent no limits unless the variables were set); the provider applied the same values as its defaults, so a learner's run is limited exactly as before.
- The runtime identity records both as `EXPLICIT`. A changed value is a new identity and needs re-certification.
- `runtime_identity --record` refuses (nothing written) when a language's observed identity differs from the configured identity on which a PASS certification is recorded. The operator either restores the configuration or passes `--accept-identity-change` (a deliberate certification event). It also refuses limits above the provider's `max_*`.

## QP-G94: no provider call inside a transaction (GR-146)

`certify_language --runner judge0`, `oracle_execute --version --runner judge0` and `quality_gate --version --runner judge0` now:
1. validate and plan with no request and no write;
2. read the provider's metadata (no transaction);
3. open or resume the ledger run in its own committed transaction;
4. execute every submission with **no transaction open**. Each ledger event is written with `transaction.atomic(durable=True)`, so a caller's open transaction makes the write itself fail. The runner also checks `judge0_ledger.assert_no_open_transaction()` before every request;
5. write the evidence, the runtime identity and the ledger's COMPLETED event in ONE short transaction. A failure there records none of them. The command says `WRITE FAILED` and names the ledger run whose `--resume` records the results **without new submissions**.

## QP-G94: the durable execution ledger (GR-148)

Two append-only tables (`groups/judge0_ledger.py`, migration 0068; database triggers refuse UPDATE and DELETE):
- `Judge0LedgerRun`: purpose, version, language, provider/host/id, the **observation** the run was checked against (GR-147), the limits, the operator's budget and the plan digest;
- `Judge0LedgerEvent`, per execution (source sha256, stdin sha256, occurrence) and attempt:

| Event | When |
|---|---|
| `INTENT` | committed **before** the POST |
| `POST_ACCEPTED` | a token came back (the token is kept only to fetch a paid-for result; it is never printed) |
| `POST_TERMINAL` | the create response already carried a result |
| `POST_NOT_SUBMITTED` | definitely no submission: never connected, or a 4xx answer |
| `POST_UNKNOWN` | the POST may have been accepted and the answer lost (read timeout, reset after sending, 5xx, an unreadable or token-less 2xx) |
| `POLLED` | one poll batch: GETs made, how it ended |
| `RESULT` | DONE (attributable; the sanitized verdict, no token), REPOLL (the token is still pending) or CLOSED (a terminal provider failure) |
| `STOPPED` | budget, deadline, provider failure or unknown outcome |
| `RECONCILED` / `ABANDONED` | an operator's attributed decision (`judge0_ledger`) |
| `COMPLETED` | written in the **same** transaction as the evidence; at most one closing event per run (unique index) |

**Resume.** Pass `--resume RUN_ID` with the same `--max-submissions` to the same command. The run must match: purpose, version, language, budget, plan (mutant file, reference) and the **live runtime digest**. Two processes can never drive one run (a session advisory lock). Replay is deterministic:
- a DONE result is returned from the ledger, with no request;
- a token is **polled, never re-POSTed**;
- a CLOSED attempt or a NOT_SUBMITTED POST gets a new attempt, within the budget;
- an UNKNOWN POST, or an INTENT with no outcome, is a **SAFE STOP**. It is never resubmitted automatically. The operator decides:

```
python manage.py judge0_ledger show --unfinished
python manage.py judge0_ledger reconcile --run RUN_ID --decision resubmit --operator U --reason "..." --confirm
python manage.py judge0_ledger abandon --run RUN_ID --operator U --reason "..." --confirm
```

`resubmit` treats each unknown POST as spent and lost. It stays counted against the budget, and the next `--resume` may POST those executions again.

**Budget across restarts.** Every INTENT whose attempt was not definitely refused counts against the run's `--max-submissions`, across every resume. A new run of the same purpose, version and language is refused while an unfinished run holds a possibly billed submission: resume it or abandon it.

**Concurrency (lead fixes for review G-02, G-04, G-05).**
- **Executing a run holds its lock** (a session advisory lock on the run) from the moment the run is opened or resumed until the command ends. A second driver is refused: "executing in another process".
- **Operator decisions take the same lock.** `judge0_ledger abandon` and `reconcile` are refused while any process (this one included) is executing the run. Before the fix, an abandon during a run let the runner keep paying for every submission, and then made every paid result unrecordable. Wait for the run to stop, or stop it, then decide.
- **Nothing is appended after the end.** Every event insert takes the run's transaction lock and re-checks *in the database* that the run has no COMPLETED/ABANDONED event. If a run is closed mid-flight by a path that bypassed the command, the runner stops before its next request and says the run "can no longer be resumed or recorded; a new run is required". It never advises `--resume` for a closed run.
- **Opening is serialised** per (purpose, version, language). A new run is also refused while another unfinished run of the same work is *executing*, even before it has spent anything. The new run is locked before its row commits.
- **A resume re-reads the ledger after it holds the lock**, so an UNKNOWN POST or an abandon written in between is seen before any request.

**Who may decide (review G-08).** On a production database, `judge0_ledger reconcile|abandon` passes the writer gates:
- role in `ALLOWED_LEDGER_OPERATOR_ROLES` (`learnlm_oracle_rw`, `learnlm_certify_rw`);
- `LEDGER_OPERATOR_PROBE` held;
- none of `LEDGER_OPERATOR_FORBIDDEN`.

Its exact grant list is `LEDGER_OPERATOR_GRANTS` (`CANONICAL_COMMAND_GRANTS["judge0_ledger"]`). It is proved sufficient and minimal in production mode by `test_qpg94_review_fixes.py`. No writing role may UPDATE, DELETE or TRUNCATE either ledger table: `JUDGE0_LEDGER_IMMUTABLE` is in every deny-list. TRUNCATE would erase the spend record that the budget and the unfinished-run refusal read.

**Certification never silently moves the configured runtime (review G-07).** `certify_language --runner judge0 --record` records an observation of the live runtime, and that observation becomes the configured runtime of every question in the language. When the live identity differs from a configured identity that holds a PASS certification, the command refuses before any submission. An example is a changed `JUDGE0_CPU_TIME_LIMIT`. To make the change deliberately, pass `--accept-identity-change`, as with `runtime_identity --record`. It withdraws eligibility on the old identity until re-certification.

**Interruption points tested** (`groups/test_qpg94_judge0_ledger.py`, all through the real command):

| Interrupted | Then |
|---|---|
| before the POST | resume POSTs it once |
| during the POST | SAFE STOP until reconciled |
| after acceptance, before the token was persisted | SAFE STOP until reconciled |
| after the token was persisted | resume polls it |
| during polling | resume polls it |
| after the terminal response, before the result was persisted | resume polls it |
| during the final certification write | nothing is recorded; resume makes 0 new POSTs |
| an operator abandon while the run executes | refused; the run completes normally (`test_qpg94_review_fixes.py`) |
| the run closed mid-flight around the command | the runner stops before its next request; nothing recorded; the message says it cannot be resumed |

In every case an interrupted run is never a completed certification.

## QP-G94: re-observation before the Oracle and the gate (GR-147)

Before any submission, a Judge0-backed `oracle_execute --version` or `quality_gate --version` re-reads `/about`, `/config_info` and `/languages/{id}` (3 metadata GETs, not billed). The live identity must:
- match `EXPECTED_RUNTIMES` exactly;
- keep the limits within the provider's maxima;
- have **the same identity digest as the certified runtime it pairs with**. Any difference is drift: provider version, runtime name, commands, limits or `/config_info`.

Drift, missing or unusable metadata, an outage (5xx, 429, a timeout) or an unexpected identity refuses with nothing sent, no evidence and no ledger run. The observation used is recorded on the ledger run (`observed_identity_digest`, `observation`).

## QP-G94: the canary and the complete budget (task 5)

**The canary** is non-production and canonical:
- the question is `countMatches(list<int32>, int32) -> int32`, with 12 cases. The expected answers are not all default (0 appears among 0..4), the inputs include the int32 extremes 2147483647 and -2147483648, and one case is the empty list. Spec: `backend/LearnLM/quality/canary/qpg94_countmatches_spec.json`;
- there is one reference per language: `quality/canary/qpg94_countmatches_references.json`. Each is entered through `reference_review`, never by hand;
- the reviewed quality-gate file is `quality/canary/qpg94_countmatches_mutants_python.json`. It holds 5 mutants: tier 1 presence-only, ignores-negatives, int-max-sentinel and skips-last; tier 2 not-equal. Set its `question` to the canary question's id before use.

Verified locally (`groups/test_qpg94_canary.py`): every language certifies PASS with reference parity on the labelled stand-in **and** on the mocked Judge0. The Oracle (24/24 SUCCESS) and the gate (PASS, 5/5 killed) also pass on the mocked Judge0. The counts below come from those mocked runs and from the code (`planned_submissions`, the Oracle and gate plans). **Nothing was sent to the live provider.**

| Stage (per run) | Billed submissions (exact plan / worst case) | Measured on the mock | Metadata GETs | Poll GETs (not billed) | Reserve | `--max-submissions` |
|---|---|---|---|---|---|---|
| Certify, per language (12 ROUND_TRIP + 12 stub + 12 reference) | 36 / 36 | 36 | 3 | 36..720 | 4 | **40** |
| Certify, 5 languages | 180 / 180 | 180 | 15 | 180..3,600 | 20 | 5 x 40 = 200 |
| Canonical Oracle (python; 12 cases x 2 runs) | 24 / 24 | 24 | 3 | 24..480 | 4 | **28** |
| Quality gate (5 mutants x (12 cases + 1 timeout confirmation)) | 16 / 65 | 16 | 3 | 16..1,300 | 5 | **70** |
| `runtime_identity` probe (optional) | 0 | 0 | 7 | 0 | 0 | n/a |
| **Total** | **220 expected / 269 worst-case plan** | 220 | 21 (+7) | 220..5,380 | 29 | **298** |

- **Retries.** No automatic re-POST. Within a run, only a token still pending at the poll cap is re-polled. A NOT_SUBMITTED POST (4xx, never connected) is not billed. An UNKNOWN POST may be billed: it needs an operator decision, and `resubmit` costs 1 more POST from the reserve.
- **Interruption reserve.** Each CLOSED attempt (status 13/14/4, invalid response) or reconciled UNKNOWN costs 1 extra POST on resume. Completed results and pending tokens cost nothing. The reserve above allows 4/4/5 such events per run; when it is spent the run stops (budget exhausted) and nothing is recorded.
- **Worst-case billed total** = the sum of the authorised budgets = **298 submissions = $0.51** at $0.0017/submission. The worst-case plan alone is 269 = **$0.46**; the expected spend is 220 = $0.37. An abandoned run followed by a new run needs a new authorisation (a new budget).

**Exact commands** (owner-run, on a NON-production alias; `manage.py`'s default alias is production and certification writes are refused there, G12):

```
# 0. Optional, no submission: observe and record the runtime (refuses a silent identity change)
python manage.py runtime_identity --record --alias <ALIAS>
# 1. Per language L in python javascript java c cpp (plan first: no request)
python manage.py certify_language --version <V> --language <L> --operator <U> --runner judge0 --plan-only --alias <ALIAS>
python manage.py certify_language --version <V> --language <L> --operator <U> --runner judge0 --max-submissions 40 --deadline-seconds 900 --record --alias <ALIAS>
# 2. Canonical Oracle on the reference language
python manage.py oracle_execute --version <V> --runner judge0 --execute --operator <U> --max-submissions 28 --alias <ALIAS>
# 3. Quality gate with the canary mutant file (question id set)
python manage.py quality_gate --version <V> --spec quality/canary/qpg94_countmatches_mutants_python.json --operator <U> --runner judge0 --record --confirm --max-submissions 70 --alias <ALIAS>
# After an INCOMPLETE: the SAME command plus --resume <RUN_ID> (never a fresh run)
```

**QP-G95: the canary campaign tool.** `backend/LearnLM/scripts/qpg95_canary_campaign.py` runs the commands above for the owner. It works only on a fresh LOCAL non-production database (`learnlm_g95_canary`): `default` and the `canary` alias must be the same database (`assert_non_production`). It never uses `manage.py` and never reads `.env`. Its subcommands:
- `prepare` and `plan`: no network.
- `execute --stage certify|oracle|gate`: refused unless both `--owner-authorized-campaign "QP-G95 canary 298"` and `SPARKLM_CANARY_LIVE=1` are given. It may reach only the configured Judge0 host. It uses the exact caps 40/28/70 and `--alias canary`. A campaign ceiling of 298 applies across every ledger run, with unfinished runs counted at their full budget.
- `status`.
- `decide`: the owner's explicit reconcile or abandon.

On INCOMPLETE it prints the exact `--resume RUN_ID` command and never starts a new run. Its evidence is NOT production certification. Step-by-step instructions: `docs/QPG95_CANARY_EXECUTION_PLAN.md`.

## Not done here

- No live run. Every test uses `groups/test_qpg91_judge0_fake.FakeJudge0`; the QP-G94 budget table is computed from mocked runs and the code, never from the live provider.
- The owner's capped first check (2026-12-11, `reports/qpg91/SPARKLM_JUDGE0_ACCOUNT_DIAGNOSTIC_REPORT.md` §7) is the only live evidence.
