# SparkLM — QP-G95 Test Evidence Index

Everything ran **locally**, against throwaway Docker PostgreSQL databases:

| Server | Port |
|---|---|
| PG 15.4 | 5432 |
| Exact PG 17.11 image | 5434 |
| PG 17.12 | 5433 |

Not used: production or Neon databases, the network, and the live Judge0. Judge0 is the in-process `FakeJudge0`, and `requests` is a tripwire in every provider test.

## 1. Full suite (final integrated code, fresh databases)

| Server | Database | Result |
|---|---|---|
| PG 15.4 (:5432) | `test_learnlm_g95_final15b` (fresh) | **8,003 passed, 0 failed**, 33 skipped, 4 xfailed (44 min) |
| PG **17.11** exact (:5434) | `test_learnlm_g95_final1711b` (fresh) | **8,003 passed, 0 failed**, 33 skipped, 4 xfailed (35 min) |

The run just before this, on the same code minus two test fixes, gave on both servers **2 failed, 8,001 passed**. Both failures were fixed:
- `common/test_execution_config.py::test_no_module_but_execution_config_reads_the_judge0_environment`: the canary script's key read is now exempted. It blanks the key for every non-live step and never reads `.env`.
- `groups/test_qpg89_integration.py::test_an_unversioned_oracle_execution_needs_no_question_version_grant`: it failed only by test order. PL/pgSQL switches to a cached generic plan, which checks the `groups_questionversion` privilege even for an unversioned execution. The test is now pinned with `DISCARD PLANS`, and it asserts that the production Oracle role holds that SELECT (GR-200).

The skips (33) and xfails (4) are pre-existing or by design:
- 4 × the v3 wrapper contract, which is Python-only;
- toolchain and baseline skips;
- the opt-in canary end-to-end test.

Run from `backend/LearnLM`:

```
TEST_POSTGRES_DB=<fresh> [TEST_POSTGRES_PORT=5434] python -m pytest -q -p no:cacheprovider --create-db
```

**Earlier runs, kept for the record:**
- **Interrupted when the session ended.** The first integrated runs were cut off when the previous session ended.
- **Stopped deliberately.** A second pair was stopped at about 50%, so the final runs would cover the review fixes. Its partial output was not used as evidence.
- **Agent C's full runs** happened while other agents were still editing:
  - PG 15: 11 failed, 7,882 passed.
  - PG 17.11: 11 failed, 7,935 passed.
  
  Every one of those failures was a cross-agent patch since applied by the lead: 7 tests in 3 files for GR-160, the feature-flag register, the alias observer, and the canary script's writer registration.
- **Agent A's full `groups` run (PG 15)** was clean: 7,055 passed, 0 failed.

## 2. New QP-G95 test files

| File | Proves |
|---|---|
| `test_qpg95_writer_gates.py` (A) | GR-155: the four writers in production mode, under real non-superuser logins. Each succeeds with exactly its grant list. Each single dropped grant is refused with the database unchanged, as is an extra forbidden grant or a wrong role. Certification is refused before any Judge0 POST. Also covers the column-grant gate fix (GR-179). |
| `test_qpg95_ledger_access.py` (A) | GR-159: only the certify and oracle lists read the token. The token-free operator view works (show, reconcile, abandon). Every production role's ledger privileges are checked, along with the census REVOKE in both directions. |
| `test_qpg95_operator_aliases.py` (B) | GR-156: alias construction. Missing pieces, invalid or injected roles, pooler hosts and shared or owner logins are refused. Secrets are never printed, and `default` is untouched. On real PG, the session runs as (person, service role), and the person alone holds nothing. Also covers the canary alias and `assert_non_production`. |
| `test_qpg95_custom_wrappers.py` (C) | GR-160: direct, encoded, split, char-code and reference wrappers never run for a learner (Run, Submit, agent), and nothing hidden appears in a response. Generated templates and every contract still work. |
| `test_qpg95_gr154_race.py` (D) | GR-154: real two-connection races, promotion and publication against an educational REJECT, in both orders, plus an identical-content sibling. Waits are observed in `pg_locks`. Also the GR-158 GET counts and the D-02 limits check. |
| `test_qpg95_canary_campaign.py` (F) | Canary guards (production-looking targets refused, nothing written). `prepare` and `plan` make no network calls. `execute` refuses without both authorisations. The mocked campaign spends exactly 180 + 24 + 16 = 220 ≤ 298; the ceiling sits at its boundary; resume prints the exact command. One end-to-end subprocess test is opt-in (skipped by default). |
| `test_qpg95_review_fixes.py` (lead) | Review M-1 (the token deny-list, with real over-granted roles refused), M-4 (libpq variables cleared; the connected-address rule) and N-11 (the GR-160 gate fails closed). |

## 3. Red, then green (each fix fails on the code before it)

| Fix | Before the fix | After |
|---|---|---|
| GR-155 writer gates | new file: 25 failed, 1 passed | 29 passed |
| GR-159 token access | replay of the old grants and reads: 3/3 failed | 20 passed |
| GR-156 aliases | 7 settings tests failed (e.g. `STATUS_USER=postgres` produced a superuser alias) | 146 passed |
| GR-160 custom wrappers | 45 failed, 24 passed; 9/9 attack wrappers executed, 6 leaked | 70 passed |
| D-01 sibling lock | reject and revise cases fail with the ACCEPT-only lock | pass |
| D-02 limits check | strict xfail (the check passed vacuously) | passes |
| Review M-1, M-4 | over-granted roles pass their gates; `PGHOSTADDR` is honoured | refused / cleared |

## 4. Mutation testing (on a copy of the tree, never the worktree; restored byte for byte)

| Set | Mutants | Caught | Notes |
|---|---|---|---|
| Lead: GR-155 (N-01..N-07), GR-159 (N-08, N-09), GR-160 (N-10..N-13) | 13 | 13 | N-11 (gate fails open on an internal error) survived at first. The lead added `test_the_learner_wrapper_gate_fails_closed_when_deciding_fails`, and it is now caught. N-04 was re-run on a clean copy, after an interrupted earlier run had left that mutant in the copy. |
| Lead: review fixes M-1 (N-14), M-4 (N-15, N-16) | 3 | 3 | |
| Agent B: aliases | 19 | 19 | |
| Agent F: canary script | 10 | 9 | The survivor removes the script's own "same database" check, which B's `assert_non_production` already enforces (a redundant layer). |
| Agent D: race safeguards | 3 | 3 | Disabling the command's lock, the 0065 trigger, or the row lock each makes the race tests fail. |

## 5. Static checks (changed files)

| Check | Result |
|---|---|
| `flake8 --select=E9,F63,F7,F82` (backend) | 0 |
| pyflakes vs `53f1c6f` | 0 new (one unused import in the canary script was removed) |
| `compileall` (groups, common, scripts, LearnLM) | OK |
| `git diff --check 53f1c6f` | 0 |
| Secret scan (counts only) | 0 Gemini/OpenAI/GitHub/RapidAPI-pattern keys, 0 literal key assignments, 0 env or credential files. `.env.example` adds comment lines only. |
| `makemigrations --check` (in suite, test settings) | clean; no new migration in QP-G95; leaf `0068_qpg94_judge0_ledger` |

## 6. Preservation

| Item | Result |
|---|---|
| Owner's 63 protected files | 63/63 sha256 unchanged |
| The 13 other worktrees (incl. wt-qpg94 at `53f1c6f`) | all 13: HEAD and `git status` hash unchanged |
| GitHub | `main` untouched at `b90f005`. Owner-authorised backups: `qp/g94-activation-certification-readiness` (`53f1c6f`) and `backup/qp-g95-wip-2026-12-19` (`ada504f`, labelled unverified WIP). |
| Test databases | none deleted. Agent F's `test_learnlm_g95_f_canary_e2e` is left in place (deletion needs owner approval). |
