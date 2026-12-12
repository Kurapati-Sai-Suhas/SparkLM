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
| Production database (existing G12 rule, both runners) | `refused on production` |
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
- **Limits:** fixed on every submission (`CERTIFICATION_LIMITS`): `cpu_time_limit` 5.0 and `memory_limit` 256000. Wall time and stack stay at the provider's defaults and are recorded as such in the RuntimeIdentity.
- **Deadline:** **one** shared deadline per run (`--deadline-seconds`, default 900, at most 3600). A submission is never started with less than 3 s left.
- **Polls:** at most 20 per submission, each bounded by what is left of the deadline.
- **Hard submission cap:** the runner counts every POST. When the budget is spent, it stops before the next POST and the run is INCOMPLETE.
- **Duplicate submissions:** once a POST returns a token, a retry of that execution re-polls the token; it is never POSTed again. A call after the execution *completed* is a new execution. The canonical Oracle runs each case twice on purpose, and replaying a result would fake determinism.
- **Headers:** `Content-Type`, `X-RapidAPI-Key` and `X-RapidAPI-Host` only. The key goes only to the configured CE host. A self-hosted `JUDGE0_URL` never receives it.
- **Rate headers:** on the pay-per-use BASIC plan, `X-RateLimit-Submissions-Limit: 0` and a **negative** remaining count are normal. They are never read as exhaustion. Only HTTP 429 is.

## Provider failures are never evidence

Anything `classify_judge0` does not attribute to the program **ends the run INCOMPLETE**:
- still queued or processing at the poll cap;
- status 4 (never requested, D2), 13, 14, or an unknown id;
- HTTP 401, 403, 404, 429 or 5xx;
- timeouts, malformed JSON, invalid base64.

`certify` runs every probe before its write transaction, and the command wraps the identity row and the certification in one more transaction. So an interrupted run writes **nothing**:
- no FAIL header;
- no BLOCKED or "vacuous" NEGATIVE_PROBE row;
- no RuntimeIdentity or observation.

The command reports `INCOMPLETE — nothing recorded`, with the submission, poll and metadata counts.

In the canonical Oracle, the runner's interruption reaches `_execute_case` as an exception. It is recorded as CASE_UNAVAILABLE (an ERROR row): never FAILED, never negative reference evidence (GR-121).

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

If the grading limits (`JUDGE0_CPU_TIME_LIMIT`, `JUDGE0_MEMORY_LIMIT`) differ from the certification limits, the command prints a warning: the certified identity is then not the one grading records.

## The host: one source of truth

`common/execution_config.DEFAULT_JUDGE0_HOST = "judge0-ce.p.rapidapi.com"` is the only default. `settings.py` holds no Judge0 constant, and `.env.example` names the same host. This is pinned by `common/test_execution_config.py` and by `test_qpg91_judge0_runner.py::test_the_host_has_one_source_of_truth_and_it_is_judge0_ce`.

QP-G90 §13 said `settings.py` and `.env.example` named Judge0 Extra CE. That came from the *historical* docstring in `execution_config.py`, which is now labelled as historical.

On 2026-12-11 the owner confirmed:
- the local configuration and Render both name `judge0-ce.p.rapidapi.com`;
- the RapidAPI account is subscribed to Judge0 CE only.

## Not done here

- No live run. Every test uses `groups/test_qpg91_judge0_fake.FakeJudge0`.
- The owner's capped first check (2026-12-11, `reports/qpg91/SPARKLM_JUDGE0_ACCOUNT_DIAGNOSTIC_REPORT.md` §7) is the only live evidence.
