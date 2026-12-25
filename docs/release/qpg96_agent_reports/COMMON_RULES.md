# QP-G96 common rules (every agent reads this first)

## Where
- **Worktree.** The ONLY place you edit is `<Project1683>/wt-qpg96`, branch `qp/g96-real-certification-release`. Its base is `2189221` (QP-G95). The backend is `wt-qpg96/backend/LearnLM`. Never touch any other worktree or the original `LearnLM` checkout; they are protected.
- **Python:** `<Project1683>/LearnLM/backend/.venv/Scripts/python.exe`
- **Tests.** Run from `wt-qpg96/backend/LearnLM` in Git Bash:
  `TEST_POSTGRES_DB=test_learnlm_g96_<agent letter>... "<python>" -m pytest -q -p no:cacheprovider --create-db <targets>`
  - Local Docker servers: PG 15 on 5432, PG 17.12 on 5433, exact PG 17.11 on 5434 (set `TEST_POSTGRES_PORT`).
  - Use only your own database names.
  - If Postgres is unreachable, say so. Never start Docker yourself.
- **Read first.**
  - `Project1683/reports/qpg95/*`: closure report, owner checklist, test evidence index, adaptive-learning proposal, canary execution plan, `register_qpg95.md` (GR-01..200).
  - `wt-qpg96/docs/{JUDGE0_RUNNER,PRODUCTION_ROLES_AND_GRANTS,OPERATOR_IDENTITY,CUSTOM_WRAPPERS,LEGACY_APPROVAL_CUTOVER,FEATURE_FLAGS,QPG95_CANARY_EXECUTION_PLAN}.md`
  - `wt-qpg96/docs/release/*`: the runbook and the QP-G94/G95 reports.
  - Migrations: `wt-qpg96/backend/LearnLM/groups/migrations/`, up to `0068`.
  - Earlier agent reports: `wt-qpg96/docs/release/qpg95_agent_reports/`.
- **New files.** Write CRLF without BOM, and keep each existing file's line endings. Run `git add -N` on any new production `.py` file so the writer guard (GR-151) scans it.

## THIS PHASE IS PREPARATION ONLY. Nothing external is authorised yet.
The owner has NOT yet authorised any of the following. Do NOT do any of them:
- any Judge0 request, including `runtime_identity --check`;
- any `execute` stage of the canary;
- creating or touching a Neon branch;
- connecting to Neon or production;
- production SQL, census, grants or REVOKEs;
- creating logins;
- Render changes;
- flags;
- push, merge or deploy.

Prepare everything so that each external step becomes one exact, reviewed command or SQL file for the owner (or for the lead, after authorisation).

## Hard prohibitions
- NO `manage.py`: its default alias is PRODUCTION Neon.
- NO reading or printing `.env` values, keys, tokens, passwords or connection strings. List variable names and presence only.
- NO git commit, push, merge, stash, reset, rebase or clean. `git add -N` is allowed.
- NO dropping databases or containers.
- NO package installs.
- NEVER treat local, stand-in or mock results as live Judge0, Neon or production evidence.
- NEVER weaken an existing gate, lock, deny-list or test.

## Owner decisions in force
- D1–D7 are unchanged. `SPARKLM_CANONICAL_SERVING` stays OFF (D6). `SPARKLM_OPERATOR_IDENTITY` stays OFF. `SPARKLM_ELIGIBILITY_CACHE_TTL` stays unset.
- Three distinct people per canonical question.
- Post-publication educational REJECT stays a manual withdrawal.
- The 2026-10-14 C/C++ function binding is authoritative.
- Gemini rotation is COMPLETE (owner, 2026-12-12). Never ask about the key; only old-key deletion and the Render update await owner confirmation.

## Evidence labels (use exactly these)
TESTED LOCALLY · MOCKED · LIVE JUDGE0 · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN

## File ownership
| Agent | Owns |
|---|---|
| A: real certification preparation | NEW `docs/release/SPARKLM_QPG96_REAL_CERTIFICATION_PREP.md`; NEW `groups/test_qpg96_canary_*.py` (only if a real defect needs a test). Canary script fixes: give the lead the exact patch. |
| B: Neon rehearsal preparation | NEW `docs/release/SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`; NEW `docs/release/qpg96_sql/` (rehearsal and grant SQL files). NEW read-only verification script `backend/LearnLM/scripts/qpg96_neon_verify.py`, which refuses unless given an explicit non-default alias; it is not run against Neon now. |
| C: production operator identity | NEW `docs/release/SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md`; NEW `docs/release/qpg96_sql/identity_*.sql`; NEW `backend/LearnLM/scripts/qpg96_identity_check.py` (read-only session_user/current_user check, alias required). |
| D: census, cutover, reseed decision | NEW `docs/release/SPARKLM_QPG96_PRODUCTION_RESEED_DECISION_REPORT.md`; NEW `docs/release/SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md`. Read-only code and doc audit; local census rehearsal on a test DB only. |
| E: independent security and release audit | NEW `docs/release/SPARKLM_QPG96_RELEASE_AUDIT.md`. Read-only. `git` read commands and `gh api` GET calls for branch protection are allowed; nothing else touches GitHub. |

## Report
Write `.../scratchpad/g96/agents/<X>_report.md` incrementally, because agents have been cut off by usage limits before. Your final message is a compact summary.
