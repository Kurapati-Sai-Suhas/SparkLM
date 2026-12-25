# Agent F: independent adversarial review of the GR-208 / GR-217 remediation (QP-G96)

Date: 2026-12-25. Reviewer: Agent F (did not write the change). Mode: review only, local only.

## Scope and method

- Reviewed: `.github/workflows/ci.yml`, `scripts/pip_audit_gate.py`, `backend/pip-audit-exceptions.json`, `backend/requirements.txt`, `groups/utils.py`, `groups/views.py`, `groups/ai_services.py`, README (about line 1172), `docs/DEPLOYMENT.md`, `docs/TECHNICAL_DEBT.md` D29, `common/test_qpg96_ci_gate.py`, `groups/test_qpg96_pdf_extraction.py`.
- Worktree: read only. Nothing in it was edited or executed.
- All execution and deliberate breaks ran on my own copy, `scratchpad/g96/freview/full`. I copied it from the LF snapshot and confirmed that every reviewed file has the same content as the worktree, ignoring CR characters.
- Interpreters:
  - The fresh CI venv (Python 3.12.10), for the new dependencies.
  - The owner venv, read-only, run with `python -B -I` so it writes no bytecode. Used for the old PyPDF2 3.0.1 / langchain-core 1.4.0 comparison, and to read the pip-audit 2.10.1 source.
- Databases: local only. Port 5432 (PG15): `test_test_learnlm_g96_freview_a`. Port 5434 (PG17.11): `test_test_learnlm_g96_freview_b`. Both were left in place and are safe to drop.
- Network: read-only metadata and advisory lookups only:
  - pypi.org JSON and the PyPI integrity (provenance) API;
  - api.osv.dev;
  - raw.githubusercontent.com release notes and changelogs (Django, DRF, Pillow, pypdf, meteorjson);
  - the Trail of Bits advisory article that the OSV orjson records cite.
  - Nothing about the user or project was sent.
- I did not run the full suite. My evidence files are under `scratchpad/g96/freview/`:
  - `pdf_compare_utils.txt`, `pdf_compare_django.txt`
  - `mutation_freview.txt`, `mutation_lead22_on_copy.txt`
  - `tools/*.py`, `net/*`

## Defects

### FR-01 - Minor - The CI tests do not pin the job-level guards: GR-208 can be re-created, or the audit neutralised, with every test green
- **Where:** `backend/LearnLM/common/test_qpg96_ci_gate.py:88-153`; `scripts/pip_audit_gate.py:48`.
- **What is wrong:** The tests check trigger keys and step strings. They do not check that the jobs actually run and fail on a qp/** push, or that the gate audits the file Render installs.
- **Evidence:** `tools/mutate_freview.py` applied each mutant to my copy, ran the three test files in full (no `-k`), and restored the files. Every file was confirmed byte-identical afterwards. The six realistic mutants all **survived** (`68 passed`):
  - F01: `DEFAULT_REQUIREMENTS = ... "requirements-ml.txt"`. The gate audits the wrong file, so production pins go unaudited.
  - F02: `continue-on-error: true` on the `dependency-audit` job.
  - F03: `if: github.event_name == 'pull_request'` on `dependency-audit`. No audit on qp/** pushes.
  - F04: the same `if:` on `backend-tests`. This is GR-208 again: no backend CI on qp/** pushes. It is also the usual way people remove duplicate push and PR runs (see FR-14), so it is a plausible future edit.
  - F05: `paths: ["docs/**"]` added to the push trigger.
  - F06: `continue-on-error: true` on the audit step.
  - Three contrived mutants also survived. They are listed for completeness only: a langsmith floor disabled by the marker `python_version < "3"`; `__import__("PIL.Image" + "Math")`; and an id regex given `.rstrip()`.
- **Fix:** Add tests that check all of the following:
  - every job except `deployment-smoke` has no `if:` and no `continue-on-error`;
  - the push and pull_request triggers have no `paths` or `paths-ignore`;
  - `gate.DEFAULT_REQUIREMENTS == REPO/"backend"/"requirements.txt"`;
  - `render.yaml` sets `rootDir: backend`, and its build command contains `pip install -r requirements.txt`, which ties the audited file to the deployed one.
- **Label:** TESTED LOCALLY.

### FR-02 - Minor - Expiry is real only when someone pushes; nothing runs the audit on a schedule
- **Where:** `.github/workflows/ci.yml:9-14`; `scripts/pip_audit_gate.py:55,182-185`.
- **What is wrong:** The gate refuses an expired exception only when CI runs. In a quiet repository:
  - on 2027-04-01 the expired Pillow exception gives no signal;
  - a new advisory against the deployed pins gives no signal either;
  - the 14-day `::warning::` appears only if a run happens to fall inside that window.
  The GR-208 pattern, a date passing with nobody told, can therefore recur on a quiet branch.
- **Evidence:** `ci.yml` has no `schedule:` trigger. None of the scheduled workflows (keepalive, maintenance, question-bank) runs the gate (read in full).
- **Fix:** Add a small separate workflow, `dependency-audit.yml`, with `schedule` (daily or weekly) plus `workflow_dispatch`, running `python scripts/pip_audit_gate.py`. Do not add `schedule` to `ci.yml`. Note that GitHub disables schedules after 60 days with no activity in a public repository.
- **Label:** DOCUMENTED ONLY.

### FR-03 - Minor - meteorjson is an alpha, temporary fork whose maintenance ends on 2027-05-31; the date lives only in prose, and SparkLM never loads it
- **Where:** `backend/requirements.txt:65-69`; owner checklist A10.
- **What is wrong:** The release now depends on a fork whose end-of-maintenance date nothing enforces. That is the same "date in a comment" failure GR-208 was about. The requirements comment does not mention the date at all.
- **Evidence (meteorjson facts):**
  - PyPI JSON: one release, 3.13.0, uploaded 2026-12-09, classifier `Development Status :: 3 - Alpha`.
  - Its README: "temporary fork... six-months maintenance window, stopping May 31st 2027".
  - The Trail of Bits article: "plan to migrate off meteorjson before the maintenance window closes".
- **Evidence (not used at runtime):** `tools/boot_import.py` ran `django.setup()`, the URLconf, `LearnLM.asgi`, `groups.views`, `groups.ai_services` and `groups.utils`:
  - Result: `LOADED: {'meteorjson': False, 'orjson': False, 'httpx2': False, 'langsmith': False, 'langchain_core': True, ... 'PIL.ImageMath': False}`.
  - After `RecursiveCharacterTextSplitter(...).split_text()` and `.create_documents()`, `langsmith` and `meteorjson` are still not loaded.
- **Evidence (size of the subtree):** `tools/closure_diff.py` shows that removing the splitter takes 17 distributions out of the production closure (113 → 96), including httpcore2, httpx2, langchain-core, langsmith, meteorjson, pyyaml, uuid-utils, xxhash and zstandard.
- **Evidence (build risk):** The floor also makes Render's build depend on meteorjson being available. If 3.13.0 were yanked, resolution would fail rather than fall back to orjson. That fails closed, but it blocks urgent deploys too.
- **Fix:** Record a dated debt item, and add an enforced sunset to the gate (for example a `sunsets` list that fails CI after 2027-05-31). Better: replace the LangChain splitter, about 40 lines for `chunk_size=500, chunk_overlap=50`, and drop `langchain-text-splitters` and `langsmith` from `requirements.txt`.
- **Label:** TESTED LOCALLY (runtime and closure); DOCUMENTED ONLY (maintenance window).

### FR-04 - Minor - Production resolution is not reproducible, and this change widens what floats
- **Where:** `backend/requirements.txt:60-69` (no lock or constraints file anywhere).
- **What is wrong:** Removing the `langchain==1.2.17` pin, and using a floor instead of a pin, lets about 17 transitive packages resolve afresh on every Render deploy. CI audits what pip resolves on CI day; Render installs what pip resolves on deploy day.
- **Evidence:**
  - Owner venv (old pins): langchain-core 1.4.0, langsmith 0.8.2.
  - Fresh venv: langchain-core 1.9.6, langsmith 0.18.3, httpx2/httpcore2 2.18.2, meteorjson 3.13.0, langchain-protocol 0.0.22.
  - PyPI upload dates: httpx2/httpcore2 2.18.2 and langsmith 0.18.3 were published on 2026-12-23, two days before this review.
- **Fix:** Generate a hashed lock (`pip-compile --generate-hashes` or `uv pip compile`). Have Render install the lock, and point the gate at the lock (`--require-hashes`).
- **Label:** TESTED LOCALLY (versions); DOCUMENTED ONLY (fix).

### FR-05 - Minor - The trigger fix depends on branch names (`qp/**` only)
- **Where:** `.github/workflows/ci.yml:11`.
- **What is wrong:** A release candidate pushed under any other prefix still gets no CI until a PR exists. The repository's own history does not follow the prefix.
- **Evidence:**
  - `git branch -r` shows `origin/qp1-question-readiness` and `origin/backup/qp-g95-wip-2026-12-19`.
  - Local branches include `qp-language-complete`, `qp-dcore-phases-0-4` and `rc/u1-u2a-combined`.
  - None of these matches `qp/**`. QP-G94/95/96 (`qp/g9x-...`) do match.
  - The repository is public, so GitHub-hosted Actions minutes are free.
- **Fix:** Use `on.push.branches: ['**']`, or `branches-ignore: ['backup/**']` on its own, since the two cannot be combined for one event. Make the jobs required checks on `main` (see FR-15).
- **Label:** TESTED LOCALLY (branch inventory); DOCUMENTED ONLY (GitHub semantics).

### FR-06 - Minor - The exception's premise, "no fixed release", is not monitored
- **Where:** `scripts/pip_audit_gate.py:154-158,186-191`; `backend/pip-audit-exceptions.json:8`.
- **What is wrong:** When Pillow ships a fix, the exception keeps hiding the advisory until 2027-03-31, and the gate never says a fix exists.
- **Evidence:**
  - pip-audit 2.10.1 `_cli.py` filters ignored vulnerabilities out of `result` before formatting, so their fix versions are never printed.
  - Today: PyPI's latest Pillow is 13.0.0, and its vulnerability `GHSA-rr9w-vmjp-9cg9` has `fixed_in: []`. So the premise is true now.
  - The second leg of the justification, that ImageMath is never used, is sound and verified (see "Verified, no defect").
- **Fix:** Run pip-audit with `--format json` (or a second audit with no ignores). Warn or fail when an ignored advisory has a non-empty `fix_versions`.
- **Label:** TESTED LOCALLY (source read, metadata).

### FR-07 - Nit - The stated reason for the langsmith floor is factually wrong (0.16.11, not 0.16.12)
- **Where:** `backend/requirements.txt:66-69`; `common/test_qpg96_ci_gate.py:338-342`.
- **What is wrong:** The comment says 0.16.12 replaced orjson and that orjson returns below the floor. The test docstring repeats this, and the test asserts that the floor excludes 0.16.11.
- **Evidence (PyPI JSON `requires_dist`):**

  | langsmith | JSON dependency |
  |---|---|
  | 0.16.10 | `orjson>=3.9.14` |
  | 0.16.11 | `meteorjson>=3.13.0` |
  | 0.16.12 | `meteorjson>=3.13.0` |

  langchain-core 1.9.6 requires `langsmith<1.0.0,>=0.16.12`.
- **Impact:** None on safety; the floor is stricter than it needs to be. But the documented reason is wrong, and the test would reject a valid 0.16.11 floor.
- **Fix:** Correct the comment. Say that the floor matches langchain-core's own floor, and that orjson returns only at 0.16.10 and below. Change the test to `not floor.contains("0.16.10")`.
- **Label:** TESTED LOCALLY.

### FR-08 - Nit - The `--strict` reason is wrong
- **Where:** `.github/workflows/ci.yml:106-109`; `docs/DEPLOYMENT.md:624-625`.
- **What is wrong:** Both say that dropping `--strict` "would silence every future finding too".
- **Evidence:** In pip-audit 2.10.1, `--strict` only makes dependency-collection failures fatal: `if spec.is_skipped(): if args.strict: _fatal(...)`. Any vulnerability exits 1 regardless: `if vuln_count > 0: ... sys.exit(1)`.
- **Fix:** Reword. `--strict` makes a dependency that cannot be audited a failure. Vulnerabilities fail the audit with or without it.
- **Label:** TESTED LOCALLY (source read).

### FR-09 - Nit - Counts and claims in docs and comments, and stale documents
- `requirements.txt:19-20`, `DEPLOYMENT.md:616` and the test docstring (lines 13-15) all say "70 advisories". That is pip-audit's row count. orjson's 4 advisories are listed twice (PYSEC and GHSA records), so there are **66 unique**. Evidence: `pip_audit_ci_exact.txt` has 8 orjson rows and 4 unique ids.
- `DEPLOYMENT.md:616-619` says "All are fixed", but one Pillow advisory is excepted, not fixed.
- `requirements.txt:24-25` says "SparkLM validates no list input". In fact `HybridRouterSerializer` validates a `ListField` and two `FloatField`s.
  - DRF's breaking change affects only `ListSerializer(many=True)`, and every `many=True` use is output-only (verified by grep). So the conclusion holds.
  - However, 3.18.1 now rejects NaN and Infinity in `FloatField`. That is harmless, but it is not mentioned.
- `docs/EXECUTION_CHECKLIST.md:252` and `docs/MASTER_ENGINEERING_ROADMAP.md:391` still list "replace PyPDF2" as open.
- The register has no GR-217 row, and its GR-208 row (line 210) still describes the old inline ignores. This may be in progress.
- **Label:** TESTED LOCALLY.

### FR-10 - Nit - The gate's input handling is fail-closed but rough
- **Where:** `scripts/pip_audit_gate.py:58,65-74,77-85,118,134,171`.
- **Evidence:** `tools/gate_edges.py`:
  - A UTF-8 BOM is refused as "not valid JSON". Windows PowerShell 5.1 `Set-Content -Encoding utf8` writes a BOM.
  - A UTF-16 file raises an uncaught `UnicodeDecodeError`: traceback, exit 1, although the documented code for a refused file is 2.
  - An id with a trailing newline (`'CVE-2026-0001\n'`) is accepted, because `re.match` `$` matches before the final newline. It is passed to pip-audit unchanged, so it never matches and CI goes red for a confusing reason.
  - With duplicate top-level `"exceptions"` keys, the last one silently wins, so a reviewer can be shown a different list from the one parsed.
  - `20270131` and `2027-W05-1` are accepted, although the error text says YYYY-MM-DD (Python 3.11+ `fromisoformat`).
  - `added` is judged in UTC. An exception committed before 05:30 IST on its `added` date is refused as being "in the future".
- **Fix:**
  - Read with `encoding="utf-8-sig"`, and catch `UnicodeDecodeError` as a refusal (exit 2).
  - Use `ID_PATTERN.fullmatch`.
  - Pass `object_pairs_hook` to reject duplicate keys.
  - Require a strict `^\d{4}-\d{2}-\d{2}$` before `fromisoformat`.
- **Label:** TESTED LOCALLY.

### FR-11 - Nit - A refused exceptions file hides the whole audit
- **Where:** `scripts/pip_audit_gate.py:172-176`.
- **What is wrong:** One expired or malformed entry exits 2 before pip-audit runs. On 2027-04-01, a newly published advisory on any other package would not appear in the CI log until the file is fixed.
- **Fix:** On refusal, still run pip-audit, without the refused ignores, for the log. Then exit 2.
- **Label:** TESTED LOCALLY (code path), DOCUMENTED ONLY (scenario).

### FR-12 - Nit - The new test module relies on undeclared dependencies
- **Where:** `common/test_qpg96_ci_gate.py:29-31` imports `yaml` and `packaging`.
- **What is wrong:** No requirements file declares either. My import scan found this module is the only `yaml` importer in the repository. Today both arrive through langchain-core (and through transformers in CI). FR-03's fix would remove them from the production closure.
- **Fix:** Declare test-only dependencies explicitly, for example in `requirements-dev.txt`, or pin them in CI.
- **Label:** TESTED LOCALLY.

### FR-13 - Info - `upload-pdf/` remains a CPU denial-of-service route for signed-in users (pre-existing; this change improves it)
- **Where:** `groups/views.py:1034-1058`.
- **What is wrong:** There is no size, page or time cap. GR-217 fixed the advisory's infinite loop, not the class of problem.
- **Evidence:** `tools/bomb_probe.py` on pypdf 7.4.2:
  - An 80 MB flate bomb raises `LimitReachedError` in 0.08 s. pypdf caps decompression at 75 MB per stream; PyPDF2 had no cap.
  - A 6,446-byte upload holding a 2 MB content stream took **1.58 s** of CPU on the desktop.
  - A linear extrapolation to the 75 MB cap gives about 1 minute on the desktop, and far more on 0.1 vCPU. Multiple pages multiply this.
- **Fix (follow-up):** Add an upload size cap and a page cap, and run extraction with a time budget.
- **Label:** TESTED LOCALLY (measured at 2 MB; larger sizes extrapolated).

### FR-14 - Info - ci.yml hardening, now that it runs on more events (pre-existing)
- No workflow-level `permissions:`, so the default token scope depends on repository settings.
- No `concurrency`, so an open qp/** PR runs CI twice per push (push and pull_request).
- Actions are pinned by tag, not by SHA.
- Widening the triggers exposes no secrets: `ci.yml` uses none, and `deployment-smoke` stays on main pushes only.
- **Fix:** Add `permissions: contents: read` and a concurrency group. Do **not** remove duplicate runs with a job-level `if:` (see FR-01, F04).
- **Label:** TESTED LOCALLY (structure).

### FR-15 - Info - Whether these gates actually gate cannot be verified from the repository
- **What is wrong:** Two things decide whether a red audit blocks anything, and neither is visible in the repository:
  - whether `dependency-audit`, `backend-tests` and `frontend-build` are required checks on `main`;
  - whether Render waits for checks before deploying. `render.yaml` sets no auto-deploy trigger, so the likely default is to deploy on each commit.

  If neither is set, a red audit blocks neither merge nor deploy.
- **Fix:** The owner should confirm branch protection, and Render's "deploy after checks pass" option. Verify the exact Blueprint field name in Render's documentation.
- **Label:** DOCUMENTED ONLY.

### FR-16 - Info - The audit does not cover requirements-ml.txt, which CI installs (pre-existing, deliberate)
- **Evidence:** `tools/osv_closure.py` on the requirements-ml closure found advisories in setuptools 81.0.0 (3), torch 2.12.0 (1) and transformers 5.9.0 (3).
- **Impact:** Not production, because `render.yaml` installs `requirements.txt` only. Record it so the scope is a known decision.
- **Label:** TESTED LOCALLY.

## Verified, no defect

- **No remaining import path to the removed packages.** An AST scan of every `.py` under `backend/`, `scripts/` and `docs/`, including import strings inside functions and dynamic `import_module`/`__import__` calls, found nothing importing langchain (umbrella), langgraph, orjson or PyPDF2. Every third-party import resolves in the fresh venv. `render.yaml` and `docker-compose.yml` have no such references, and there is no Dockerfile or Procfile.
- **Static checks reproduced in the fresh venv:**
  - `pip check` is clean;
  - flake8 with CI's selection reports 0;
  - compileall is OK;
  - `export_languages --check` is OK (it needs the frontend's `languages.generated.json` present).
- **pypdf vs PyPDF2.** I compared 17 PDFs in 3 modes: a file object (`utils`), `InMemoryUploadedFile` and `TemporaryUploadedFile` (`views`). The PDFs covered text, blank, two pages with one blank, flate, a bad startxref, truncated, garbage, empty, and RC4-40/128 and AES-128/256 with an empty or a set user password. Results:
  - Outcomes were the same, apart from the module name of the exception class.
  - Two cases improved:
    - The crafted PDF with an unterminated comment **hangs PyPDF2 for more than 15 s in every mode**, and takes 0.03 s in pypdf.
    - AES PDFs with an empty user password now decrypt. PyPDF2 raised `DependencyError: PyCryptodome is required`.
  - Error text in the 500 body changes. For example, garbage now gives "Stream has ended unexpectedly" instead of "EOF marker not found".
  - A richer three-page PDF generated with PyMuPDF gave an identical text hash in both libraries.
- **Text splitting.** Splitter output was identical under langchain-core 1.4.0 and 1.9.6 (218 chunks, sha256 `afe0d7e6b9267d43`).
- **Memory.** The imports this change touches use 87.7 MiB vs 85.4 MiB before, about +2.5 MiB.
- **Django 5.2.18 to 5.2.20.** None of the affected APIs is used: `__range`, `parse_header_parameters`, `cache_page`/`UpdateCacheMiddleware`, `truncatechars_html`, `build_absolute_uri`, GIS, formsets.
- **DRF 3.18.** Every `many=True` use is output-only.
- **Pillow 13.**
  - SparkLM calls only `Image.open` and `.convert('RGB')`, and none of the removed APIs.
  - The cp312 x86_64 wheel tags are the same as 12.3.0: `manylinux_2_27`/`2_28`.
- **Platform fit for Render.**
  - Every installed distribution's Requires-Python admits Render's 3.12.7.
  - meteorjson has a cp312 manylinux2014 x86_64 wheel.
  - The Linux closure is a subset of the Windows closure; only tzdata and colorama are Windows-only. So the local Windows audit is representative of CI.
- **The Pillow exception is matched correctly.** In pip-audit 2.10.1, `--ignore-vuln` matches aliases (`has_any_id`). OSV's canonical id is `GHSA-rr9w-vmjp-9cg9` with alias `CVE-2026-137940`, so the CVE id in the file works. A gate run with pip-audit missing exits 1, which is fail-closed.
- **Independent advisory check.** An OSV `querybatch` over the 115-distribution `requirements.txt` closure as resolved, using metadata only, returned exactly one hit: `pillow 13.0.0 GHSA-rr9w-vmjp-9cg9`, the excepted advisory.
- **meteorjson provenance and fixes.**
  - PyPI attestation publisher: GitHub `trailofbits/meteorjson`, workflow `artifact.yaml`, environment `pypi`. I checked the metadata only; I did not verify the Sigstore signature cryptographically.
  - Trail of Bits states that its changes are limited to fixes for the orjson vulnerabilities, and its changelog lists the fix for colliding hash keys.
- **ImageMath is unreachable.** No installed third-party package references ImageMath, and inside PIL only `ImageMath.py` itself does. So the reachability argument behind the exception holds.
- **ci.yml structure.**
  - `workflow_dispatch:` with no value is accepted.
  - `qp/**` matches `qp/g94-…`, `qp/g95-…` and `qp/g96-real-certification-release`.
  - `deployment-smoke` still runs on main pushes only.
  - No scheduled workflow is coupled through `workflow_run`.

## Lead's claims

| Claim | Result |
|---|---|
| New tests plus `common/test_ci_workflows.py`: 68 passed | **Reproduced** on PG15 and PG17.11 (my copy) |
| 22/22 deliberate breaks killed | **Reproduced** with the lead's mutants re-pointed at my copy. My 10 extra mutants: **0/10 killed** (FR-01) |
| PyPDF2 hangs and pypdf finishes on the crafted PDF | **Reproduced independently**, including through Django uploaded-file objects |
| pip check, flake8 0, compileall, export_languages | **Reproduced** |
| New pins: "No known vulnerabilities found, 1 ignored", exit 0 | **Not re-run.** pip-audit's resolver downloads every wheel, which is outside the metadata-only network permission. **Corroborated** by the OSV querybatch above |
| Old pins: 70 advisories | **Not re-run.** Consistent with the output file and with OSV data (66 unique; FR-09) |
| Frontend 232/232, build and guard | **Not re-run.** This change does not touch the frontend |
| Full suite (lead's `ci/full_1711.txt` shows 8290 passed, 33 skipped, 4 xfailed) | **Not reproduced**, as instructed. Observed in the lead's file only. `full_15.txt` was still in progress (69%) |

## Verdict: CONDITIONAL PASS

I found no Critical or Major defect, and no way for the gate to exit 0 while an advisory is unignored. The dependency changes are behaviour-safe for SparkLM's call sites, and PDF handling improves.

Conditions before merge:
1. **GitHub Actions must be green on the pushed release commit**, for backend, dependency audit and frontend. The audit log must show "1 ignored". GR-208 is not closed by local reproduction.
2. **FR-01: add the CI-structure tests**:
   - no job-level `if:` or `continue-on-error` on the gated jobs;
   - no `paths` filters;
   - `DEFAULT_REQUIREMENTS` tied to `render.yaml`.
3. **Fix the factual errors** in FR-07, FR-08 and FR-09 (comments and documents only).

Tracked follow-ups (record each in the register with a date):
- FR-02: a scheduled audit, before 2027-03-17, when the 14-day warning window opens.
- FR-03: a meteorjson sunset, or removal of LangChain, before 2027-05-31.
- FR-04: a hashed lock file.
- FR-05: CI on every branch.
- FR-06: detect when an excepted advisory gains a fix.
- FR-15: the owner confirms required checks and Render's auto-deploy behaviour.
