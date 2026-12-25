# QP-G96 Agent E report (incremental)

## Task 1 – release integration (in progress)
- wt-qpg96 HEAD = 2189221 (2189221 1cc294c04a91561774504b4e1627200cf), worktree clean.
- `git ls-remote origin`: main = b90f0052be1d...; qp/g95-production-path-closure = 21892211cc29... (already on remote); backup/qp-g95-wip-2026-12-19 = ada504f.
- b90f005 IS an ancestor of 2189221 (merge-base --is-ancestor exit 0) -> fast-forward possible.
- Range: 39 commits, 324 files, +86,098 / -4,043.
- Includes WIP commits: ada504f "WIP (UNVERIFIED) QP-G95 checkpoint ... backup only", cf4297e "wip(rc)".
- Includes docs/release/qpg95_agent_reports/* (8 files, agent reports + COMMON_RULES).
- Main migration leaf = 0054_contract_migration_action_class; range adds 16 groups migrations 0055(x2)..0068 incl. merge 0059. No other app migrations.
- Repo history: main = first-parent chain of "Merge pull request #23..#27" merge commits.
- No studysphere-ai-11/, requirements*.txt, scripts/ (root), render.yaml or .github changes in range. settings.py changed (operator aliases via common/operator_aliases.py).
- Migrations forward: all additive/nullable or defaulted; 17 triggers incl. BEFORE UPDATE/DELETE ON groups_question, append-only on approvals/reviews/qualityrun; RunPython forward = noop (reverse guards only). AddConstraint CHECKs on existing tables (0055q,0056q,0057,0060,0064,0066,0068) could fail on prod data -> Neon rehearsal needed. 0062/0067 SECURITY DEFINER owned by the migrating login.

## Task 2 – deploy triggers (in progress)
- render.yaml: service sparklm-api, plan free, rootDir backend; startCommand = migrate --noinput && ensure_submission_partitions && daphne; healthCheckPath /healthz; NO autoDeploy / branch keys -> dashboard/defaults decide (UNVERIFIED).
- ci.yml: push+PR on main; backend-tests (ankane/pgvector:latest, pytest groups common), dependency-audit (pip-audit --strict, two ignores EXPIRED 2026-10-01!), frontend-build, deployment-smoke (push to main only, continue-on-error).
- maintenance.yml (cron 03:17 UTC) and question-bank-validation.yml (cron 17:15 UTC, reconcile_hidden_tests calls live Judge0, --limit 25) run main HEAD code against PRODUCTION with repo secrets -> after merge they run 2189221 code, independent of Render deploy timing.
- vercel.json: no git config; no frontend change in range -> a Vercel rebuild of same frontend only.
- /healthz exposes no build id (GR-35 open) -> deployed commit cannot be verified from the app.
- gh: NOT authenticated -> branch protection UNVERIFIED (no other GitHub access used).
- Prior merges #25-#27: committer=GitHub, two parents, custom title -> GitHub "Create a merge commit". Recommend same (PR, merge commit; not squash/rebase/FF).
- 2189221 tree = 5980f6b67e1af22be3b82e90c17f80b094a32f5d (b90f005 tree f9fafc58...).
- Ledger writers are operator commands only (certify_language, oracle_execute, quality_gate, judge0_ledger, canary script); no web path -> GR-183 window harmless until first ledger write.

## Task 3 – findings so far (new, E-G96-xx)
- 01 Major (procedure): owner checklist Step 4 orders grants/REVOKE (4.2) before merge (4.4), but 0055-0068 tables only exist after migrate; auto-migrate makes "before" impossible. Fix: manual-first migrate (table-owner login, lock_timeout) -> REVOKE+grants -> merge; or deploy -> REVOKE before first ledger writer.
- 02 Minor: maintenance.yml/question-bank-validation.yml run main HEAD on production with repo secrets; post-merge they run new code (schema skew if they fire mid-deploy; reconcile_hidden_tests billed Judge0 daily outside ledger, limits always sent GR-158). GitHub secret JUDGE0_API_KEY freshness unknown.
- 03 Major (verification gate): CI never ran on this code (push/PR to main only; no PR opened). pip-audit ignore expiries 2026-10-01 passed. CI PG image ankane/pgvector:latest unpinned.
- 04 Minor: /healthz no build id (GR-35) -> deployed commit only verifiable via Render dashboard/API.
- 05 Minor: render.yaml lacks branch/autoDeploy; failed migrate mid-way leaves partially-applied migrations under old code.
- 06 Minor hygiene: WIP commits ada504f/cf4297e in range; qpg95_agent_reports/COMMON_RULES.md has absolute local paths incl. Windows username (public repo).
- 07 Minor: operator_aliases refuses legacy alias whose USER == web login (new behaviour) -> every manage.py on such an operator machine fails to load settings.
- 08 Nit: canary verify_campaign_target swallows ImportError of assert_non_production (scripts/qpg95_canary_campaign.py:463-466); own checks still apply.
- 09 Nit: 0062 SECURITY DEFINER helper functions keep PUBLIC EXECUTE (0067 revokes); low info exposure.
- 10 Minor: runbook stale (RC 3f60987, leaf 0066, "no activation writer").
- gh not authenticated: branch protection UNVERIFIED.
Next: write docs/release/SPARKLM_QPG96_RELEASE_AUDIT.md (CRLF).

## Task 4 – DONE
- Wrote wt-qpg96/docs/release/SPARKLM_QPG96_RELEASE_AUDIT.md (CRLF, no BOM, 258 lines): RC def, integration analysis, deploy triggers, security re-audit (E-G96-01..10), gate checklist G0-G8 (all external gates NOT RUN), safe procedure (PR + merge commit, manual-first migrate order A, REVOKE verify f,f, remote-hash verification via ^1/^2/^{tree}, Render/healthz checks), rollback (PITR; never migrate backwards; revert PR, no force), verdict NO-GO.
- Nothing committed, pushed or run externally.
