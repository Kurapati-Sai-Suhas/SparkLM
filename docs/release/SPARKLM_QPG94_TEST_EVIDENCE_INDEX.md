# SparkLM — QP-G94 Test Evidence Index

Everything here ran **locally**, against throwaway Docker PostgreSQL databases.

| Database server | Port |
|---|---|
| PG 15.4 | 5432 |
| Exact PG 17.11 image | 5434 |
| PG 17.12 | 5433 |

What was **not** used:
- No production or Neon database.
- No network: `requests` is a tripwire in every Judge0 test, and Judge0 is the in-process `FakeJudge0`.
- No live provider.

## 1. Full suite (final code)

| Server | Database | Result | Duration |
|---|---|---|---|
| PG 15.4 (:5432) | `test_learnlm_g94_final15b` (fresh) | **7,675 passed, 0 failed**, 32 skipped, 4 xfailed | 29 min 33 s |
| PG **17.11** exact (:5434, `17.11 (Debian 17.11-1.pgdg13+2)`) | `test_learnlm_g94_final1711` (fresh) | **7,675 passed, 0 failed**, 32 skipped, 4 xfailed | 27 min 55 s |

Run command, from `backend/LearnLM`:

```
TEST_POSTGRES_DB=<fresh> [TEST_POSTGRES_PORT=5434] python -m pytest -q -p no:cacheprovider --create-db
```

The skips are pre-existing:
- 4 × the v3 wrapper contract, which is Python-only (`test_qpg94_wrapper_invariant.py`);
- baseline-generation and toolchain skips.

The 4 xfails are pre-existing as well. **None** of them is a QP-G94 finding. D-F2's three xfails are gone, because patch P2 is wired in.

Earlier full run on PG 15 (before the last fixes): 7,673 passed, 1 failed. The failure was `test_qpg88_database_guards::test_f15…`. The new `LEDGER_OPERATOR_FORBIDDEN` named evidence tables without forbidding their destruction for `groups_qualityrun`. This is fixed, and the property test now holds for it.

## 2. QP-G94 test files

| File | Owner | What it proves |
|---|---|---|
| `test_qpg94_activation.py` | A | Activation writer: dry run, refusals, idempotency, supersession, operator identity, two-connection concurrency |
| `test_qpg94_reviewer_separation.py` | A | Three distinct people at recording, approval, promotion, publication and eligibility; both chains, every order |
| `test_qpg94_judge0_limits.py` | B | One limits source; invalid values refused before any request; certified runtime never moved silently |
| `test_qpg94_judge0_ledger.py` | B | Durable ledger; seven forced interruption points; budget across restarts; one process per run; append-only in the database; migration 0068 |
| `test_qpg94_judge0_reobserve.py` | B | Re-observation before the Oracle and the gate; drift refused with nothing sent |
| `test_qpg94_canary.py` | B | The canary certifies PASS in all five languages on the stand-in **and** on the mocked Judge0; Oracle 24/24; gate 5/5 |
| `test_qpg94_trust_codes.py`, `test_qpg94_trust_report.py`, `test_qpg94_serving_filters.py`, `test_qpg94_serving_cache.py` | C | Structured codes; trust report on the approved version; serving filters; per-request memo and process cache |
| `test_qpg94_grants_canonical.py`, `_locking.py`, `_cutover.py`, `_validation.py`, `_support.py`, `test_qpg94_identity_production.py` | D | Every command's grant list on real non-superuser roles: sufficient, minimal (every single drop refused, database byte-identical) and no excess write; row-lock decision; cutover sizing SELECTs; operator identity |
| `test_qpg94_wrapper_invariant.py` | lead | GR-128: no hidden data in any executable built for a learner (16 pass, 4 skipped: v3 is Python-only) |
| `test_qpg94_review_fixes.py` | lead | Regressions for review findings G-01..G-10 and GR-157, plus the G-M15 guard (26 tests) |
| `test_execution_identity.py::test_limits_invalid_after_the_post_do_not_fail_the_submission` | lead | G-11: grading provenance never turns a paid submission into a 500 |

## 3. Proof that the review fixes are real (red, then green)

The 25 regression tests written for the findings were copied into the **reviewed snapshot**, the tree as it stood when Agent E reviewed it. There, **all 25 fail**, each on the defect it names:
- G-01: the keys do not move and a cached positive is reused;
- G-02: the abandon is accepted and the run keeps POSTing to 36;
- G-03, G-07 and G-08: DID NOT RAISE;
- G-10: coded APPROVAL_CHAIN_INVALID;
- G-11: ExecutionConfigError escapes;
- GR-157: "provider failed".

On the fixed tree, all of them pass. The G-M15 guard test was added after the mutation run, below.

## 4. Mutation campaign (on a copy of the tree, never in the worktree)

Harness: `mutate_observe.py`. Every edit must match exactly once, and the original bytes are restored and verified after each mutant.

| Set | Mutants | Killed | Survived |
|---|---|---|---|
| Agent E's set (activation, separation, ledger, provider, evidence, re-observation, limits, cache, serving) | 25 (+ G-M26 below) | 24 at first | **G-M15** at first: the ledger's own runtime check was never reached by its guard, because the policy check refused the changed runtime earlier |
| G-M15b (after the lead added `test_a_resume_on_a_changed_provider_configuration_is_refused`) | 1 | 1 | 0 |
| G-M26: migration 0067 lock function takes a share lock (fresh database) | 1 | 1 | 0 |
| Lead set L-M01..L-M22: one or more per review fix, the GR-157 message and both full-suite fixes | 21 | 21 | 0 |
| **Total** | **47** | **47** | **0** |

All mutants were killed by a **behavioural** test failure; none was killed only by an import error. Restore was byte-exact for every mutant, and the worktree was untouched: the mutation ran in `scratchpad/g94/M_tree`.

## 5. Static checks (changed files)

| Check | Result |
|---|---|
| `flake8 --select=E9,F63,F7,F82` (whole backend) | 0 |
| pyflakes vs the `d31be48` baseline | 0 new warnings except the intentional model re-export in `groups/models.py` (marked `# noqa: F401`; pyflakes does not read noqa) |
| `compileall` (groups, common) | OK |
| `git diff --check d31be48` | 0 |
| Secret scan (counts only; no value printed) | 0 Gemini-pattern files; 0 key-like assignments; 0 env or credential files |
| `makemigrations --check` (under test settings, in the suite) | clean; leaf `0068_qpg94_judge0_ledger` |

## 6. Preservation

| Item | Result |
|---|---|
| Owner's 63 protected files (original checkout) | 63/63 sha256 unchanged |
| The 12 other worktrees | HEAD and `git status` hash unchanged |
| Disposable test databases | none deleted |
