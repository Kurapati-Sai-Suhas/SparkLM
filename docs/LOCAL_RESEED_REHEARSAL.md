# Local reseed rehearsal (QP-G92) — runbook

`backend/LearnLM/scripts/qpg92_local_reseed_rehearsal.py` rehearses the
canonical question lifecycle end to end on a **fresh local database**, with
**synthetic questions only**, through the **real management commands**
(`call_command`). It is a drill for the operators and a regression check for
the chain; it is not certification, it touches no production data and no
external service, and nothing it produces is eligible for adaptive serving.

## 1. What it does

For each synthetic question (`--questions N`, 1–5, deterministic content
"count entries above a threshold", 12 cases):

| # | Step | Command | Expected on `test_learnlm_g92_reseed*` | Expected on `learnlm_g92_reseed*` |
|---|---|---|---|---|
| 0 | migrate to the leaf | `migrate` | OK | OK |
| 1 | seed a DRAFT synthetic question | (one guarded ORM insert) | OK | OK |
| 2 | pre-image batch capture + freeze | `preimage_capture --local --apply` (x2) | OK | OK |
| 3 | DRAFT → PENDING_REVIEW | `question_status --local --apply` | OK | OK |
| 4 | canonical version | `version_record_canonical --apply` | OK | OK |
| 5 | references, five languages | `reference_create` + `reference_review submit/approve/activate` | OK | OK |
| 6 | stand-in certification, five languages | `certify_language --runner local --record` | OK (CERTIFIED, NOT ELIGIBLE) | REFUSED (D3: stand-in only on `test_*`) |
| 7 | Oracle | `oracle_execute --version --runner local --execute` | OK | skipped/refused |
| 8 | quality gate | `quality_gate --version --runner local --record --confirm` | OK | skipped |
| 9 | technical review | `question_review --version` then `question_review_record --version` | OK | skipped |
| 10 | educational review | `educational_review_record --decision accept` | OK | OK |
| 11 | approval | `question_approve --version` | OK | skipped |
| 12 | promotion | `question_promote --version` | **REFUSED** (stand-in evidence never writes trust, D3) | skipped |
| 13 | publication attempt | `question_status --to PUBLISHED` | **REFUSED** (not promoted) | **REFUSED** |
| 14 | per-language states | `question_trust_report --version --json` | labels incl. `LOCAL STAND-IN — ASSURANCE UNKNOWN — NOT ELIGIBLE` | — |

A step whose command has no `--version` option yet is reported `PENDING`;
a step whose prerequisite failed is `SKIPPED`. Every step records
`expected` and `as_expected`; `unexpected` lists the steps that did not
behave as the table says.

## 2. Guards (each refuses before anything is written)

1. Database name must match `^(test_)?learnlm_g92_reseed[a-z0-9_]{0,40}$`.
2. Host must be loopback (`127.0.0.1`, `::1`, `localhost`); after Django is
   configured the resolved host is checked again with the suite's locality
   predicate (`conftest._is_local`, restated in the script: shipped code may
   not import test support), and the live connection is re-checked immediately
   before the seeding write.
3. Refused if `DJANGO_SETTINGS_MODULE` is anything but `LearnLM.settings`,
   if `DJANGO_DEBUG=false`, or if any of `RENDER`, `RENDER_SERVICE_ID`,
   `RENDER_EXTERNAL_URL`, `DATABASE_URL` is set.
4. `.env` is never read: `dotenv.load_dotenv` is replaced by a no-op before
   `LearnLM.settings` is imported. The test plugin `sparklm_test_isolation`
   (the module `pytest.ini` loads first) is then imported, so the run gets the
   suite's exact redirect: `POSTGRES_*` local, `PREIMAGE_*` blank,
   `JUDGE0_API_KEY` blank, `JUDGE0_URL=http://127.0.0.1:9`.
5. Every production alias variable (`REMEDIATE_USER`, `PREIMAGE_USER`,
   `HIDDENTEST_USER`, `CONTRACT_USER`, `BOILERPLATE_USER`, `ORACLE_USER`,
   `APPROVE_USER`, `PROMOTE_USER`, `STATUS_USER`) and provider credential is
   blanked; Django must resolve exactly one alias, `default`. Only the NAMES
   of blanked variables are reported, never values.
6. A socket guard refuses any Python-level connection that is not loopback
   (libpq's own connection is pinned to the loopback host by guard 2).
7. The database must not exist. `--fresh` drops and recreates it only if it
   carries this script's marker comment (`COMMENT ON DATABASE … IS
   'sparklm-qpg92-local-reseed-rehearsal (synthetic, disposable)'`), so it can
   only ever recreate a database the script itself made. The marker is
   re-checked before the seeding write.
8. `manage.py` is never used (its default alias is production).
9. Question ids start at `AUTO_QUESTION_ID_FLOOR` (1,000,000, the value in
   `groups/conftest.py`; a QP-G92 test keeps the two equal), as in the test suite, so a synthetic id can never collide
   with a production id or the content-quarantine list.

The local stand-in runner keeps its own guard: it refuses a database whose
name does not start with `test_` (owner decision D3). The script does not
bypass it; on `learnlm_g92_reseed*` the stand-in steps are reported REFUSED.

## 3. Running it

From `backend/LearnLM` (Git Bash), with the project venv's Python. Local
Docker PostgreSQL: 15 on 5432 (`learnlm_postgres`), 17.12 on 5433
(`learnlm_pg17_g90`), 17.11 on 5434 (`learnlm_pg1711_g91`).

```bash
PY=../../../LearnLM/backend/.venv/Scripts/python.exe

# Always first: guards, settings, read-only server check. Creates nothing.
$PY scripts/qpg92_local_reseed_rehearsal.py --dry-run
$PY scripts/qpg92_local_reseed_rehearsal.py --db test_learnlm_g92_reseed --port 5434 --dry-run

# The rehearsal (ONLY when the lead/owner says so):
$PY scripts/qpg92_local_reseed_rehearsal.py --db test_learnlm_g92_reseed --port 5434
# Again on the same name (recreates only the marked database):
$PY scripts/qpg92_local_reseed_rehearsal.py --db test_learnlm_g92_reseed --port 5434 --fresh
```

Options: `--db`, `--host` (loopback only), `--port`, `--user`
(`postgres`; password from `TEST_POSTGRES_PASSWORD`, default the
docker-compose local value), `--questions N`, `--fresh`, `--dry-run`.

Exit codes: `0` summary printed (read `result` / `unexpected`), `2`
refused by a guard, `3` unexpected error (summary carries the last
traceback lines).

## 4. Output (`sparklm.qpg92.local_reseed_rehearsal.v1`)

One JSON object on stdout:

* `database`, `host`, `port`, `server_version`, `mode`, `content`
  (`SYNTHETIC ONLY`), `judge0` (`NOT USED`), `runtime_label`
  (`LOCAL STAND-IN — ASSURANCE UNKNOWN — NOT ELIGIBLE`),
  `blanked_environment` (names), `django_aliases` (`["default"]`),
  `d3_standin_allowed`, `version_options` (which commands accept
  `--version`);
* dry run: `plan`, optional `would_refuse`, `result`;
* rehearsal: `groups_leaf_applied`, `steps[]` (`step`, `status`
  OK/REFUSED/ERROR/PENDING/SKIPPED, `detail` (first lines), `expected`,
  `as_expected`), `questions[]` (`question_id`, `version_id`,
  `languages.{python,javascript,java,c,cpp}` with the trust-report
  `labels`, the stand-in state, `eligibility: NOT ELIGIBLE` and
  `eligible_claimed` which must be `false`), `unexpected[]`, `result`,
  `eligibility`.

## 5. After a run

The database is disposable and holds only synthetic rows; leave it or
recreate it with `--fresh`. Never point the script at another database, and
never copy anything from it into a real one.

## 6. Known gaps

* The registry `groups/question_writers.py` must list the script before it
  is committed (the writer guard scans tracked files and will flag its one
  `Question.objects.create`); proposed entry in the QP-G92 Agent D report.
* Promotion and publication are refused by design on stand-in evidence; the
  configured-runtime path (Judge0 or its in-process fake) is not part of this
  rehearsal.
