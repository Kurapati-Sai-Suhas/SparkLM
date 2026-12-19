# QP-G95 common rules (every agent reads this first)

## Where
- **Worktree.** The ONLY place you edit is `C:/Users/Suhas/OneDrive/Documents/Notes/Project1683/wt-qpg95`, on branch `qp/g95-production-path-closure`. Its base is `53f1c6f` (QP-G94). The backend is `wt-qpg95/backend/LearnLM`. Never touch `wt-qpg94` or any other worktree; they are protected.
- **Python:** `C:/Users/Suhas/OneDrive/Documents/Notes/Project1683/LearnLM/backend/.venv/Scripts/python.exe`
- **Tests.** Run them in Git Bash from `wt-qpg95/backend/LearnLM`:
  `TEST_POSTGRES_DB=<your db> "<python>" -m pytest -q -p no:cacheprovider --create-db <targets>`
  - Use `--create-db` first, then `--reuse-db`. Use `--create-db` again after ANY migration change.
  - Local Docker servers: PG 15 at 127.0.0.1:5432; PG 17.12 at 5433; exact PG 17.11 at 5434 (`TEST_POSTGRES_PORT`). The password is the test default.
  - Use ONLY your own DB names, prefixed `test_learnlm_g95_<agent letter>`. Never drop or touch other databases.
  - If Postgres is unreachable, say so. Do not start Docker yourself.
- **Read first** (read only):
  - `Project1683/reports/qpg94/*`: the readiness report, owner checklist, preflight, test evidence index, research plan, and `register_qpg94.md` (GR-01..177).
  - `wt-qpg95/docs/{JUDGE0_RUNNER,CANONICAL_ACTIVATION,OPERATOR_IDENTITY,PRODUCTION_ROLES_AND_GRANTS,LEGACY_APPROVAL_CUTOVER,FEATURE_FLAGS}.md`
  - `wt-qpg95/docs/release/*` (QP-G93 runbook and checklist).
  - QP-G94 agent reports: `.../scratchpad/g94/agents/{A,B,C,D}_report.md` and `E_review.md`.
- **New files.** Write CRLF without BOM, and keep each existing file's line endings; most files are CRLF. After creating a new production `.py` file, run `git add -N <file>` so the writer-registry guard (`groups/test_question_writer_guard.py`, GR-151) scans it.

## File ownership (stay inside yours; give the lead exact patches for anything else)

| Agent | Owns (may edit) |
|---|---|
| A (GR-155 writer gates, GR-159 ledger tokens) | `groups/management/commands/_preimage_ops.py`; `version_record_canonical.py`, `question_versions.py` (the command), `certify_language.py`, `educational_review_record.py` (gate parts only); the ledger read paths in `groups/judge0_ledger.py` and `groups/management/commands/judge0_ledger.py`; `docs/PRODUCTION_ROLES_AND_GRANTS.md`; NEW tests `groups/test_qpg95_writer_gates*.py` and `groups/test_qpg95_ledger_access*.py`; and existing `groups/test_qpg94_grants_*.py` (to update the BLANKET_REFUSAL expectations) |
| B (GR-156 aliases) | `backend/LearnLM/LearnLM/settings.py` (DATABASES / operator aliases only); `.env.example` files; `docs/OPERATOR_IDENTITY.md`; NEW tests `groups/test_qpg95_operator_aliases*.py` |
| C (GR-160 custom wrappers) | Wrapper construction and loading: `groups/execution_contract.py`, the wrapper/build parts of `groups/coding_views.py` and `groups/services.py`, `groups/question_readiness.py`, `groups/suite_admission.py`; a NEW `docs/CUSTOM_WRAPPERS.md`; NEW tests `groups/test_qpg95_custom_wrappers*.py`. **The only agent allowed ONE migration**, `0069_qpg95_*` depending on `0068_qpg94_judge0_ledger`, and only if truly needed. |
| D (audit, GR-154 race test) | Read-only audit, plus a NEW test `groups/test_qpg95_gr154_race.py`. NO doc edits: give the lead exact text. |
| E (adaptive-learning proposal) | ONLY `.../scratchpad/g95/agents/E_ADAPTIVE_LEARNING_ARCHITECTURE_PROPOSAL.md`. No code. |

Nobody except C creates a migration. If you need a change in a file you do not own, write the exact patch into your report and keep going.

## Hard prohibitions
- NO network calls of any kind: Judge0, Google, Neon, Render, LLMs. Mock every provider with `FakeJudge0` and the `requests` tripwire. NO `runtime_identity --check` against the live provider.
- NO `manage.py`: its default alias is the PRODUCTION Neon database.
- NO reading or printing of `.env` values, keys, tokens, passwords or connection strings.
- NO git commit, push, merge, stash, reset, rebase or clean. `git add -N` is allowed.
- NO edits outside your owned files in wt-qpg95.
- NO dropping databases or containers.
- NO package installs or downloads.
- NEVER treat stand-in or mock evidence as Judge0 certification.
- NEVER weaken an existing safeguard, lock, deny-list or test isolation.

## Owner decisions in force
- **D1–D7 are unchanged.** In particular: D3, stand-in evidence is test-DB only and NOT ELIGIBLE; D5, JS int64 returns are unsupported; D6, `SPARKLM_CANONICAL_SERVING` stays OFF; D7, the names are cert-policy-1 and canonical-1.
- **Three distinct people:** technical reviewer ≠ educational reviewer ≠ approver. Refuse rather than weaken.
- Post-publication educational REJECT stays a manual withdrawal.
- `SPARKLM_OPERATOR_IDENTITY` stays OFF. `SPARKLM_ELIGIBILITY_CACHE_TTL` stays unset.
- Function kinds only. The C/C++ function-binding contract of 2026-10-14 is authoritative: no whole-program generation.
- GR-106/110/112/115/124 and Phase A E-01 are preserved. Accepted risks GR-161 and GR-176 stay as they are.

## Method
- Inspect the real code first.
- Work RED → GREEN → refactor.
- In tests, drive REAL management commands via `call_command`, under real local non-superuser roles where privileges matter. Reuse `groups/test_qpg94_grants_support.py` (service_login, NOINHERIT person login with `-c role=`, `state_fingerprint`).
- Every refusal must leave no partial evidence or state change. Assert it.

## Report
Write `.../scratchpad/g95/agents/<X>_report.md` INCREMENTALLY: update it after each milestone, because agents have been cut off by usage limits before. Include:
- status per task;
- files changed;
- tests added, with exact results;
- RED evidence;
- proposed patches for files you do not own;
- residual risks.

Label claims [CODE], [TEST], [ASSUMPTION]. Your final message is a compact summary.
