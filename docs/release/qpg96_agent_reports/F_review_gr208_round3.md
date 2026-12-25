# Agent F, round 3: verification of the fixes for N-01 to N-08 (QP-G96, GR-208 / GR-217)

Date: 2026-12-25. Review only, local only. I did not edit the worktree (wt-qpg96), did not touch the `final3` databases, and used no network this round. Paths below are relative to `SCRATCH` (`scratchpad/g96`).

## How I verified

- **Review copy.** `SCRATCH/freview/full3` is my round-2 copy with the 8 files changed in the worktree laid over it, as LF.
  - Every code file under `backend/`, `scripts/`, `.github/` and `render.yaml` matches the worktree (CR ignored).
  - The 7 changed code files also match the lead's snapshot `SCRATCH/rem3/full`.
  - After every mutation run, all files were restored byte-identical, and the worktree's `git status` is unchanged.
- **Tests (targeted only).**
  - `test_qpg96_ci_gate.py`: **113 passed**.
  - Gate + `test_ci_workflows.py` + `test_keepalive_contract.py` + PDF tests: **158 passed on PG15 and 158 passed on PG17.11**.
  - Databases: `test_test_learnlm_g96_freview_e` and `_f`.
- **Probes.** I re-ran `SCRATCH/freview/tools/gate2_probe.py` and `gate2_edges.py` against the new gate.
- **Real pip-audit output.** The lead's captured real pip-audit 2.10.1 JSON (`SCRATCH/rem/inspect_real.json`, 114 dependencies) went through the new `parse_inspection`, `check_exceptions` and `sunset_status`. I also read the lead's real gate run, `SCRATCH/rem3/gate_real_run.txt`.
- **Mutation.**
  - My 34: the 24 from round 2, re-anchored, plus 10 new. Runner `SCRATCH/freview/tools/mutate_round3.py`; output `SCRATCH/freview/mutation_round3.txt`.
  - The lead's 52, re-pointed at my copy: `SCRATCH/freview/mutation_lead52_on_copy.txt`.

## 1. Probes against the new gate

| Probe | Round 2 | Round 3 |
|---|---|---|
| Baseline: a sunset has passed and meteorjson is resolved | 3 | **3**, unchanged |
| Baseline: a fix is published for a `no-fixed-release` exception | 5 | **5**, unchanged |
| P1: meteorjson skipped by pip-audit, past its sunset | 0 | **4** "pip-audit did not audit meteorjson" |
| P2: empty dependency list, past a sunset | 0 | **4** "no usable dependency list" |
| P3: a fix published, keys renamed | 0 | **4** "no 'vulns' list for pillow" |
| P4: the excepted advisory missing from the output | 0 | **4** "does not report this advisory for pillow" |
| P5: an exception keyed by GHSA, JSON without aliases | 0 | **4** "advisory … without … aliases" |
| P6: text after the JSON | 4 | **4** |

The FR-10 input handling is unchanged:
- a BOM is accepted;
- UTF-16 is refused, and `main()` exits 2;
- an id with a trailing newline, loose date formats, duplicate keys (nested too), an unknown top-level key and `"sunsets": null` are all refused;
- `added` one day ahead of UTC is accepted, two days ahead is refused.

## 2. Each round-2 finding

| Finding | Status | Evidence |
|---|---|---|
| **N-01** (Minor) | **Fixed** | The inspection runs with `--strict --aliases on`. `parse_inspection` requires: a non-empty list; every dependency with a name, a version and a `vulns` list; no `skip_reason`; and every advisory with an `id`, plus `fix_versions` and `aliases` as string lists. `check_exceptions` requires each exception to be reported for its own package (exit 4 if not), checks the premise both ways (exit 5), and reports duplicate rows once. pip-audit is pinned to 2.10.1 in both workflows, and a test ties the pins to `PIP_AUDIT_VERSION`. P1–P5 all fail closed (§1). The **real** pip-audit 2.10.1 JSON parses cleanly; the Pillow advisory is verified through its alias list; and the sunset fires when judged on 2027-06-01. |
| **N-02** (Nit) | **Fixed** | Now killed: R03 (`needs`), R04 (a cron that never fires), R07 (sunset grace), R08 (empty list), R12/F07 (expiry warning), R13 (Pillow premise). F09, an ImageMath import built at run time, is accepted as a limit of a text-based guard, and I agree. |
| **N-03** (Nit) | **Fixed** | Checklist B3 lists the exact check names, `Backend Tests (pytest + Postgres)`, `Dependency Audit (pip-audit)` and `Frontend Vite Build`, and says not to require `Dependency Audit (scheduled)`. |
| **N-04** (Nit) | **Fixed** | The `test_keepalive_contract.py` docstring now says PyYAML is pinned (FR-12) and explains why the test still parses plain text. |
| **N-05** (Nit) | **Fixed** | The gate docstring notes that pip-audit's own usage errors also exit 2, and that the log says which. |
| **N-06** (Info) | **Accepted; the reasoning holds** | langchain-core, which production installs through langchain-text-splitters, requires PyYAML and packaging. The exact pins add determinism, not a package. |
| **N-07** (Info) | **Fixed in the readiness report** (line 137 now names the two improvements). **The register GR-208 row is still the round-2 text** ("CI's toolchain", "full suites green", "33/33"), which the lead says is being finalised. | |
| **N-08** (Info) | **Fixed** | `ci.yml` sets `timeout-minutes: 20` on the audit job; the scheduled job also has 20. A test requires both, and requires each to be at most 30. |

## 3. Deliberate breaks

- **The lead's 52, run on my copy: 52/52 killed.** This reproduces `SCRATCH/rem3/mutation_rem3b.txt`. The lead's first run (`mutation_rem3.txt`) was 51/52 with R08 surviving, as the readiness report states.
- **My 34: 27/34 killed.**
  - Killed: all 23 re-anchored round-2 mutants except F09; S04 (sunset fails on its own day); S05 (`fix_versions` may be missing); S09 (warnings never printed); S10 (an unhelpful "not reported" message).
  - Survivors:
    - **S01:** any advisory of the package verifies an exception;
    - **S02:** the premise uses only the first matching row;
    - **S03:** exit precedence swapped, so a false premise wins over unverified;
    - **S06:** `skip_reason` accepted when a version is present;
    - **S07:** a dependency name is not required;
    - **S08:** `--progress-spinner off` dropped from the inspection;
    - **F09:** accepted, as above.
- **What the survivors mean.**
  - **S01, S02 and S03: the real code is correct, but no test pins the behaviour.** I checked directly with `check_exceptions`:
    - With two Pillow exceptions where A is no longer reported and B still is, the real code reports A as unverified (exit 4). The S01 mutant would treat B's advisory as verifying A.
    - With duplicate rows that disagree, one listing a fix, the real code takes the union and reports a false premise (exit 5).
    - With both an unverified and a false-premise exception in one run, the real code exits 4 and prints both messages.
  - **S06, S07 and S08 are equivalent in practice.**
    - pip-audit 2.10.1 never writes `skip_reason` together with a version, and `--strict` turns a skip into a fatal error with no JSON.
    - A dependency without a name would raise a `KeyError` later, which still gives a non-zero exit.
    - The spinner flag is cosmetic.

## 4. New problems looked for

- **False failures on real GitHub runners: none found.**
  - The strict parser accepts real pip-audit 2.10.1 output: 114 dependencies, all with `name`/`version`/`vulns`; the Pillow advisory carries `aliases: ["GHSA-rr9w-vmjp-9cg9"]` and `fix_versions: []`; no skip entries.
  - The pip-audit 2.10.1 formatter source confirms this layout: resolved dependencies are always written with `name`, `version` and `vulns`, and with `--aliases on` every advisory gets `id`, `fix_versions` and `aliases`.
  - The Linux dependency set is a subset of the Windows one (round 1), and the decision audit already ran with `--strict`.
  - Residual risk: the gate now resolves twice over the network, so a transient PyPI failure can turn the job red. That fails closed, and the 20-minute limit bounds it.
- **The new exit-4 "advisory not reported" rule: sound.**
  - After an upgrade past the vulnerable version, or when an advisory is withdrawn, the gate exits 4 with an actionable message ("remove the exception in a reviewed commit"). It forces stale exceptions out.
  - A side benefit: while at least one exception exists, it doubles as a canary for an outage of the vulnerability data. The decision audit alone would pass that silently.
- **The `fix-deferred` reverse check: sound.** One caveat: when a fix is published but OSV has not yet recorded it, a legitimately `fix-deferred` entry would exit 5 until the data catches up. This is rare, fails closed, and the message says what to change.
- **The `PIP_AUDIT_VERSION` tie: sound as a test-time tie** between the constant and both workflow pins. The gate neither checks nor logs which pip-audit is actually running. A different version with a different layout fails closed; with the same layout it passes, which is correct. Logging the version would make failures easier to diagnose (R3-03).
- **Time bombs in the tests: none.** Date-dependent tests either use the fixed `TODAY` or build dates from the real UTC date. The sunset used in the fail-closed tests (2025-06-01) stays in the past. The Pillow premise pin passes vacuously once the entry is removed. The deliberate CI dates, 2027-03-31 and 2027-05-31, are intended and recorded in GR-218.
- **GitHub Actions validity.** `timeout-minutes` at job level and the `pip install pip-audit==2.10.1` steps are valid. Workflow structure is unchanged from round 2 apart from those lines.

## 5. New findings (round 3)

### R3-01 - Nit - Three correct behaviours of `check_exceptions` and `main()` are untested
- **Where:** `backend/LearnLM/common/test_qpg96_ci_gate.py`, section 5b.
- **What is wrong:** Mutants S01, S02 and S03 survive, although the real code is right (§3). Specifically:
  - an exception is matched only by its id or alias, not by any advisory of the same package;
  - the premise uses the union of duplicate rows;
  - "unverified" (exit 4) takes precedence over "false premise" (exit 5), as the lead's note says.
- **Fix:** Add three small tests:
  - a package that reports a different advisory leaves the exception unverified (exit 4);
  - duplicate rows where only one lists a fix give exit 5;
  - one unverified plus one false-premise exception give exit 4, with both messages printed.
- **Label:** TESTED LOCALLY.

### R3-02 - Nit - The exceptions file's `_about` text is out of date
- **Where:** `backend/pip-audit-exceptions.json`, `_about`.
- **What is wrong:** It still says only that the gate "fails when a 'no-fixed-release' exception's advisory gets a fix". It does not mention the `fix-deferred` reverse check, or that an exception whose advisory is no longer reported fails until it is removed. Whoever edits the file reads this text first.
- **Label:** DOCUMENTED ONLY.

### R3-03 - Info - The gate does not log the pip-audit version it runs
- **Where:** `scripts/pip_audit_gate.py:90`.
- **What is wrong:** `PIP_AUDIT_VERSION` is enforced against the workflow pins by a test only. Printing `importlib.metadata.version("pip-audit")`, and warning when it differs from the constant, would make an exit 4 caused by a layout change easy to diagnose.

### R3-04 - Info - Release-document completion
- The register GR-208 row still has its round-2 wording (N-07; being finalised).
- The readiness report still has placeholders: `{{TREE_DIFF}}`, `{{F3_*}}` and `{{F_REVERIFY}}`. Fill them from the `final3` suites and this report before the documents are treated as final.

## Verdict: CONDITIONAL PASS

All of N-01 to N-08 are fixed or accepted with sound reasoning. N-01, the only Minor finding, is fixed:
- every fail-open probe now exits 4;
- the real pip-audit 2.10.1 output still passes;
- the lead's 52/52 reproduces on my copy.

No new defect above Nit was found.

**Only condition:** GitHub Actions green on the pushed release commit, which needs the owner's authorisation.

Recommended, not blocking: the three R3-01 tests, the R3-02 `_about` text, and R3-04 before the release documents are final.

## Round 3 addendum (2026-12-25): R3-01, R3-02, R3-03 and R3-04

Same rules as before: worktree read only, the `final3` databases untouched, no network.

- **Review copy.** I refreshed `SCRATCH/freview/full3` from the worktree as LF, and it again matches every code file.
  - The gate itself has not changed since round 3.
  - `test_qpg96_ci_gate.py` and `pip-audit-exceptions.json` match the lead's `SCRATCH/rem3/full`.
- **Tests.** Database `test_test_learnlm_g96_freview_e`:
  - `test_qpg96_ci_gate.py`: **116 passed**;
  - with the PDF and workflow tests: **143 passed**, the same as the lead's baseline.

| Item | Result | Evidence |
|---|---|---|
| **R3-01** | **Fixed** | Three new tests, read and run:<br>- `test_each_exception_needs_its_own_advisory_reported`: exit 4, A's message only;<br>- `test_disagreeing_duplicate_rows_count_any_listed_fix`: exit 5;<br>- `test_an_unverified_exception_outranks_a_false_premise`: exit 4, both messages.<br>My round-3 survivors S01, S02 and S03, re-run on my copy, are now **3/3 killed** (`SCRATCH/freview/mutation_round3_addendum.txt`). The lead's runner reports **55/55** (`SCRATCH/rem3/mutation_rem3c.txt`); I read that summary but did not re-run all 55. The equivalent survivors S06, S07 and S08, and the accepted F09, are unchanged. |
| **R3-02** | **Fixed** | `_about` now covers the second inspection:<br>- an advisory no longer reported for its package means remove the entry;<br>- a `no-fixed-release` advisory with a fix fails;<br>- a `fix-deferred` advisory with no fix fails;<br>- an inspection that proves nothing fails;<br>- a sunset fails after its date while the package is resolved.<br>The text matches the gate's behaviour. The file is still valid; `test_the_real_exceptions_file_is_well_formed` passes. |
| **R3-03** | **Deferral accepted** | It is Info only. The audit step's `pip install pip-audit==2.10.1` output already prints the installed version in both workflows' job logs. Changing the gate right before its first real CI run is not worth that convenience. Keep it on the QP-G97 list. |
| **R3-04** | **In progress, accurate** | The register GR-208 row now says "CI's tool versions (on Windows, not on GitHub's Linux runners)" and has placeholders `{{F3_SUMMARY}}` and `{{F3_VERDICT_SHORT}}`, to be filled before the commit. One Nit: the row says "52/52 (round 3)", but the latest count with S01–S03 is 55/55. |
| **GR-224** (new, outside this change) | **Recorded; not verified by me** (no network) | It is worded carefully: it was read from the public GitHub API, and the run logs were not read. It is pre-existing on `main` and an owner action. It is consistent with checklist B4: the new weekly audit is subject to the same 60-day disabling. |

**Final verdict: CONDITIONAL PASS.** The only condition is a green GitHub Actions run on the pushed release commit, which needs the owner's authorisation. No open finding above Nit; the only one left is "52/52" → "55/55" in the GR-208 row.
