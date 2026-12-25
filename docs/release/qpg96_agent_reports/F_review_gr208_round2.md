# Agent F, round 2: re-verification of the GR-208 / GR-217 remediation (QP-G96)

Date: 2026-12-25. Review only, local only. I did not edit the worktree, and I did not touch the `final2` databases.

## How I verified

- **Review copy.** I built `scratchpad/g96/freview/full2` from my round-1 copy and laid the changed worktree files over it, converted to LF. Afterwards **every one of the 609 code files under backend/, scripts/, .github/ and render.yaml matched the worktree** (CR differences ignored). All mutation runs ended with every file restored byte-identical. The worktree's `git status` is unchanged.
- **Interpreter and databases.** Fresh CI venv (Python 3.12.10). Local databases `test_test_learnlm_g96_freview_c` (PG15, port 5432) and `test_test_learnlm_g96_freview_d` (PG17.11, port 5434); safe to drop.
- **Network.** PyPI JSON for PyYAML and packaging only.
- **Tests run (targeted only):**
  - `test_qpg96_ci_gate.py`: **79 passed**.
  - `test_qpg96_ci_gate.py` + `test_qpg96_pdf_extraction.py` + `test_ci_workflows.py`: **106 passed on PG15 and 106 passed on PG17.11**.
  - The other test that reads `requirements.txt` (`test_kt_readiness` torch check): 2 passed.
- **Static checks.** flake8 with CI's selection reports 0. pyflakes (F) on the gate and the test is clean. The gate compiles. All five workflows parse.
- **Evidence files** in `scratchpad/g96/freview/`:
  - `mutation_round2.txt` and `mutation_lead33_on_copy.txt`;
  - the scripts `tools/mutate_round2.py`, `tools/gate2_probe.py` and `tools/gate2_edges.py`.

## (a) Each round-1 finding

| FR | Status | Evidence |
|---|---|---|
| FR-01 | **Fixed** | All six survivors (F01–F06) are now killed. They are re-anchored copies of my mutants in my own runner, plus the same mutants in the lead's runner. New structural tests pin: no `if:`/`continue-on-error` on gated jobs or their steps; only `deployment-smoke` is conditional; no `paths` filters; `DEFAULT_REQUIREMENTS` matches `render.yaml` (`rootDir: backend`, `pip install -r requirements.txt`); a read-only token; no environment markers. Remaining smaller gaps are in N-02. |
| FR-02 | **Fixed** | `dependency-audit.yml` is valid:<br>- cron `23 4 * * 1` plus `workflow_dispatch`;<br>- `contents: read`;<br>- `timeout-minutes: 20`;<br>- it runs the same gate.<br>Tests pin it (mutants M04, M05, M06 and R05 killed). It takes effect only once the file is on `main`, since GitHub runs schedules from the default branch; the doc says so. |
| FR-03 | **Fixed, with a fail-open edge (N-01)** | A `sunsets` entry holds meteorjson, 2027-05-31. A probe gives exit 3 for a passed sunset while meteorjson is resolved, and exit 0 once it is gone. The 30-day warning works (M14 killed). |
| FR-04 | **Recorded accurately** | GR-219: lock file, owner, QP-G97. |
| FR-05 | **Fixed** | Push trigger `branches-ignore: ["backup/**"]`. GitHub accepts it, and it does not combine `branches` with `branches-ignore`. Tag pushes do not trigger. Tests cover main, `qp/…`, `qp1-…`, `qp-…`, `rc/…`, `fix/…`, and the `backup/` exclusion (M01 and R02 killed). |
| FR-06 | **Fixed for today's pip-audit output; fail-open under output drift (N-01)** | A probe gives exit 5 when a fix is published, matched through an alias. `fix-deferred` exceptions are exempt by design. I confirmed in the pip-audit 2.10.1 source that JSON output includes aliases by default (`--aliases auto` means on for JSON). |
| FR-07 | **Fixed** | The comment and the test now say 0.16.11 switched to meteorjson and 0.16.10 and below need orjson. The test asserts that the floor excludes 0.16.10. |
| FR-08 | **Fixed** | `ci.yml` (lines 120-122) and `DEPLOYMENT.md` now say vulnerabilities fail the audit with or without `--strict`. |
| FR-09 | **Fixed** | "70 advisory rows (66 unique)"; "all but one fixed; one excepted"; "every many=True use is output-only" plus the FloatField NaN note; EXECUTION_CHECKLIST and ROADMAP updated; register GR-217 row present. |
| FR-10 | **Fixed** | `tools/gate2_edges.py` results:<br>- a BOM is accepted;<br>- UTF-16 is refused, and `main()` exits **2**;<br>- an id with a trailing newline is refused;<br>- duplicate keys are refused, nested ones too;<br>- `20270131` and `2027-W05-1` are refused;<br>- `added` = today+1 is accepted and today+2 refused;<br>- an unknown top-level key, or `"sunsets": null`, is refused. |
| FR-11 | **Fixed** | A refused file still lists every finding on stderr and exits 2. The decision audit does not run (M15 killed). |
| FR-12 | **Fixed** | `PyYAML==6.0.5` and `packaging==26.4` are declared. Both are the latest releases, have Linux cp312 wheels (or are pure-Python) and no advisories on PyPI. See N-06 for a note. |
| FR-13 | **Recorded accurately** | GR-220. |
| FR-14 | **Partly fixed, as stated** | `permissions: contents: read` in `ci.yml` at workflow level, and in `dependency-audit.yml`. SHA pinning and concurrency are recorded in GR-221. |
| FR-15 | **Recorded accurately** | GR-222 plus checklist B3. B3 has a check-name issue (N-03). |
| FR-16 | **Recorded accurately** | GR-223. |

## (b) Deliberate breaks

- **The lead's 33 mutants, re-pointed at my copy: 33/33 killed.** This reproduces `rem/mutation_rem.txt`.
- **My mutants: 16/24 killed** (10 from round 1, re-anchored, plus 14 new).
  - Killed:
    - F01–F06 and F08 (marker), F10 (`rstrip`);
    - R01 frontend `continue-on-error`; R02 qp/** excluded; R05 scheduled job dispatch-only; R06 `--check-only` in CI;
    - R09 premise check flipped; R10 inspection skipped; R11 decision status ignored; R14 meteorjson sunset moved to 2099.
  - The 8 survivors are discussed under N-01 and N-02:
    - F07 / R12: the 14-day expiry warning is removed or never fires;
    - F09: ImageMath reached through a dynamic import (contrived);
    - R03: the audit job `needs: [deployment-smoke]`;
    - R04: a cron that never fires (31 February);
    - R07: sunsets get 30 days' grace;
    - R08: "no usable dependency list" returns `[]`;
    - R13: the real Pillow entry's premise is flipped to `fix-deferred`.

## (c) New findings in round 2

### N-01 - Minor - The inspection fails open on output it can parse but that proves nothing
- **Where:** `scripts/pip_audit_gate.py`:
  - lines 271-273: the inspection runs without `--strict`, and does not pass `--aliases on` explicitly;
  - lines 290-293: an empty dependency list is accepted;
  - lines 296-300: `dep.get("vulns") or []`;
  - lines 303-314: an excepted advisory is never required to appear;
  - lines 319-324: a dependency with no version, meaning pip-audit skipped it, counts as absent.

  Both workflows also run `pip install pip-audit` unpinned.
- **What is wrong:** The lead's statement that every outcome other than a clean read is non-zero holds only for output that cannot be parsed. Several parseable inspection results end in **exit 0** although the sunset or the premise was never checked.

  The decision audit itself is unaffected, so the advisory decision stays sound. What weakens is the two checks this round added so that dates and premises stop depending on prose, and which the register now calls "enforced".
- **Evidence:** `tools/gate2_probe.py` drives `main()` with scripted pip-audit output and no network.
  - Baselines behave: a passed sunset gives exit 3; a published fix gives exit 5.
  - These cases give **exit 0**:
    - **P1:** meteorjson present but skipped (`skip_reason`, no version), past its sunset.
    - **P2:** `{"dependencies": []}`, past a sunset.
    - **P3:** a fix published, but the keys renamed (`vulnerabilities` / `fixed_in`), for example after a pip-audit upgrade.
    - **P4:** the excepted advisory missing from the inspection entirely, which means either a stale exception or changed output.
    - **P5:** an exception keyed by the GHSA id, and JSON without aliases.
  - Mutant **R08** (the "no usable dependency list" branch returns `[]`) survives, so that branch is untested.
  - Text after the JSON gives exit 4, so that case is correctly fail-closed.
- **Fix:**
  - Add `--strict` to the inspection, so a skip becomes fatal, no JSON is printed, and the gate exits 4.
  - Pass `--aliases on`.
  - Require a non-empty dependency list, and a version on every dependency.
  - Require every `no-fixed-release` exception's id to appear among the inspected advisories; if it does not, exit 4 as stale or unverifiable.
  - Pin pip-audit in both workflows (for example `pip-audit==2.10.1`).
  - Add a test for each case.
- **Label:** TESTED LOCALLY (mocked pip-audit output).

### N-02 - Nit - Smaller test gaps (the remaining mutation survivors)
- **Where:** `common/test_qpg96_ci_gate.py`:
  - lines 171-193: no check on `needs`;
  - lines 251-272: the cron fields are not checked;
  - lines 540-561: sunsets are tested only 1.5 years past;
  - the real entry's premise is not pinned;
  - the 14-day exception warning (gate lines 386-388) has no test.
- **Survivors:**
  - **R03:** `needs: [deployment-smoke]` on a gated job silently skips it on every non-main push. The skipped smoke job makes its dependants skip too.
  - **R04:** cron `23 4 31 2 *` passes the schedule test but never fires.
  - **R07:** a 30-day sunset grace survives.
  - **R13:** the real Pillow entry can be changed to `fix-deferred`, switching off FR-06 for the one real exception, with every test green.
  - **F07/R12:** the warning path is untested.
  - **F09:** a contrived dynamic import of ImageMath.
- **Fix:**
  - Assert that gated jobs `need` only other gated jobs.
  - Assert the cron fields are `M H * * D`, with D a single digit 0-6.
  - Add boundary tests: on the sunset day the gate warns and passes; the next day it exits 3.
  - Pin the Pillow premise, or require `fix-deferred` entries to name the fixed version.
  - Test the 14-day warning.
- **Label:** TESTED LOCALLY.

### N-03 - Nit - Owner checklist B3 uses the wrong check names
- **Where:** `docs/release/SPARKLM_QPG96_OWNER_ACTION_CHECKLIST.md:30`.
- **What is wrong:** The real check names are the job `name:` values: `Backend Tests (pytest + Postgres)`, `Dependency Audit (pip-audit)` and `Frontend Vite Build`.
  - A required check whose name never reports blocks every PR.
  - B3 should also warn not to require `Dependency Audit (scheduled)`, which never runs on PRs.
- **Label:** DOCUMENTED ONLY.

### N-04 - Nit - A docstring is now stale
- **Where:** `common/test_keepalive_contract.py:20-22`.
- **What is wrong:** It says PyYAML "is not pinned in backend/requirements.txt and has previously broken CI here". It is now pinned. That history also confirms FR-12 was worth fixing.

### N-05 - Nit - The exit-code contract has a collision
- **Where:** `scripts/pip_audit_gate.py:47-49`.
- **What is wrong:** pip-audit's own usage errors exit 2 (argparse), the same code as "refused". Both are non-zero, so this is documentation only.

### N-06 - Info - Production requirements now pin two test-only libraries exactly
- **Where:** `backend/requirements.txt:97-100`.
- **What is wrong:** `PyYAML==6.0.5` and `packaging==26.4` are what pip resolves today, so nothing conflicts now. But exact pins of very common libraries in the file Render installs can force pip to backtrack, or fail, when a floating transitive dependency later raises its floor.
- **Option:** a CI-only `requirements-dev.txt`, or `>=` floors.

### N-07 - Info - Wording in the release documents
- **Readiness report line 129:** "17 PDFs × 3 upload modes give the same results". Round 1 found the same results *apart from two improvements*: the crafted PDF no longer hangs, and AES PDFs with an empty password now open. Error texts also differ.
- **Register GR-208 row:**
  - "Every CI job reproduced … with CI's toolchain": it was reproduced on Windows with CI's tool versions, not on ubuntu runners.
  - "full suites green" refers to the runs from before this round.

### N-08 - Info - The CI audit job has no time limit
- **Where:** `.github/workflows/ci.yml:94-138`.
- **What is wrong:** No job in `ci.yml` sets `timeout-minutes`. The audit now resolves twice over the network, and `subprocess.call`/`run` have no timeout. A stalled PyPI request can hold the check for GitHub's 6-hour default. The scheduled workflow has 20 minutes.
- **Fix:** Add `timeout-minutes: 20` to the `ci.yml` audit job.

## Is a full re-run needed?

Not for this round's correctness:
- no application code changed;
- the two new pins equal the installed versions, so the test environment is identical;
- every test whose inputs changed has been run (CI gate, workflow, PDF and requirements-reading tests).

The `final2` suites you are running are good hygiene but not a condition. The run that matters is GitHub Actions on Linux with a fresh resolution.

## Verdict: CONDITIONAL PASS

All twelve fixes are confirmed: FR-01, 02, 03, 05, 06, 07, 08, 09, 10, 11, 12, and FR-14 in part. The four recorded items (FR-04, 13, 15, 16) are worded accurately. No path lets the advisory decision exit 0 with an unignored advisory. The lead's 33/33 is reproduced, and the gate rejects GitHub-invalid or GR-208-reviving workflow edits.

Conditions:
1. **GitHub Actions green on the pushed release commit** (owner authorisation). This necessarily stays open.
2. **N-01:** make the inspection fail closed (inspection `--strict`, `--aliases on`, a non-empty versioned dependency list, every `no-fixed-release` advisory seen, pip-audit pinned, with tests). If you prefer not to fix it now, record the limitation in GR-218 and stop calling the premise check "enforced". This is about 10 lines of code.

Recommended, not blocking: N-02 tests, N-03 check names, N-08 timeout, and the N-04 to N-07 wording.
