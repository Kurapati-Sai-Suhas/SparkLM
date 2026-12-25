# QP-G96 Agent F review (in progress)

Started 2026-12-24. Read-only on wt-qpg96; repros in scratchpad/g96/F_tree.

## Progress log
- Full suite launched on worktree (read-only, PYTHONDONTWRITEBYTECODE): PG15 5432 db test_learnlm_g96_f15; PG17.11 5434 db test_learnlm_g96_f1711. Logs: scratchpad/g96/F_work/full_pg15.log, full_pg1711.log.
- Area 5 (Neon package) TESTED LOCALLY on PG 17.11 (5434), fresh DB test_learnlm_g96_f_neon, owner stand-in g96f_owner (NOLOGIN CREATEROLE), Neon default privilege emulated (ADP owner -> SELECT census), census SELECT ALL at 0054:
  - qpg96_branch_migrate.py (F_tree copy) 0054 -> 0069 step by step: ALL APPLIED.
  - verifier --stage migrations: 6/6 PASS (50 triggers, 21 functions, 4 SECDEF).
  - verifier --stage grants BEFORE 10/20: 9/20 (census_token=true; census+pilot SELECT on both identity tables) -> confirms B-1.
  - 10_roles_and_grants + 20_census_revokes applied (rc 0) -> verifier 20/20 ALL PASS; census token false; identity tables 0 rows.
  - 30: V1 21 rows, V2 5 rows, V3 0 rows, V4 activate+owner(+postgres superuser); 40: 17 migrations, 50 triggers, 21 functions, I8 old index 0.
  - identity_02 x2 + identity_03 x2 (two ACTIVE logins on one staff account) + identity_90 R2 inside ONE rolled-back transaction: works; trigger refuses re-point (user_id), rename (db_role), DELETE, note rewrite, created_at change, id change, re-activation; duplicate db_role INSERT refused by UNIQUE; R2 revocation + note extension accepted. 0 leftover logins.
- Repros written in F_tree (pass = gap exists): groups/test_f_repro_g96.py (F-03, F-03b, control), groups/test_f_repro_verify.py (F-05). 6 passed on PG15 (db test_learnlm_g96_f_repro).
- Mutation probes (F_work/f_mutate.py, F_tree copy, restored byte-exact): see "Mutation results" below.

## Draft findings (A/B/C/D/L; P pending) — severity-ranked
No Blocker or Major found so far.
- F-01 Minor (canary, A-4): `metadata` NO-GO raises `Refused` (scripts/qpg95_canary_campaign.py cmd_metadata ~L1182) and `main` then prints "REFUSED by a guard - nothing written past this point" with exit 2 (~L1362-1367) although up to 7 live GETs were sent and the JSON + journal were written. Owner cannot tell "never contacted Judge0" from "contacted, NO-GO". Fix: dedicated NoGo exception/exit code (or label by command), wording "7 metadata GETs sent; nothing recorded in any database".
- F-02 Nit (canary A-1): `live_judge0_config` pins host/provider/limits/ids but not JUDGE0_RESULT_MODE / POLL_*; a stray JUDGE0_RESULT_MODE=wait gives a NO-GO after the GETs instead of a pre-request refusal (execute is unaffected: ledger runner always polls). No test for a stray JUDGE0_API_HOST (code refuses it; add the parametrize row).
- F-03 Minor (census D96-03): `census_gates.held_writes` checks current_user only, through INHERITed privileges. Not checked: (a) membership WITHOUT inherit in a writer role (SET ROLE reachable), (b) the person login's own privileges (SET ROLE NONE reachable). Repro test_f_repro_g96.py: gate passes, census runs, the same connection then UPDATEs groups_question. Mitigation holds: the collection runs in a READ ONLY snapshot (control test) and production requires default_transaction_read_only=on, so Minor. Fix: refuse if current_user or session_user is a member (any option) of any role, and run held_writes for session_user too.
- F-04 Nit (census D96-01): on production the `--alias default` refusal comes after describe_target + schema + role gates have already queried through `default` (read-only catalog reads). Move the alias check first.
- F-05 Minor (Neon package): scripts/qpg96_neon_verify.py `_is_loopback("")` is True (L162-168) and docs/release/qpg96_sql/qpg96_branch_migrate.py `is_loopback("")` likewise (L83-89); neither clears libpq variables (PGHOST, PGHOSTADDR, PGSERVICE, PGOPTIONS...) as the canary does since QP-G95 M-4. An existing legacy operator alias with no HOST passes resolve_alias with NO --expect-host-prefix (libpq then uses PGHOST); PGHOSTADDR can redirect a "127.0.0.1" target past --refuse-host-prefix. Nothing connects remotely BY DEFAULT (confirmed), but the guards are weaker than documented. Repro test_f_repro_verify.py. Fix: pop the canary's _LIBPQ_ENVIRONMENT list in prepare_environment; treat empty host as non-loopback (refuse).
- F-06 Minor (Neon package): no automated test exercises the verifier's or the driver's refusals (default alias, pooler, prefix, overlap, wrong owner, unreviewed migration, read-only session); B's evidence is a manual run. Add tests (loopback DB) before the branch rehearsal.
- F-07 Minor (identity/census consistency): the runbook and operator_aliases support a PERSONAL census login (CENSUS_ROLE=learnlm_census_ro), but identity_02's login regex has no `census` function and qpg96_identity_check.py refuses `--alias census`; identity_07 keeps learnlm_census_ro as a shared LOGIN. Either state "census = legacy shared login only for QP-G96" or add census to identity_02 (+ ALTER ROLE ... SET default_transaction_read_only = on) and to the identity check.
- F-08 Info: Neon default privileges keep handing learnlm_census_ro (and learnlm_pilot_rw by INHERIT) SELECT on every FUTURE table; 20_census_revokes.sql must be re-run after every migration creating a sensitive table (documented in the file). The census gate only refuses the ledger tables. Owner decision.
- F-09 Minor (GR-190 scope): Elo is now runtime-independent (verified + mutant killed), but the learner-facing XAI payload (groups/coding_views.py `_compute_xai` ~L1606-1621, engines/tensor_builder.py L38-39) still turns first-case execution time/memory into "Time Complexity"/"Space Complexity" scores and can name one as the dominant factor. Not a rating, but runtime is still presented as learner evidence. Register as residual.
- F-10 Nit (Elo): accepted-answer insight text changed (elo_engine.py L64) — a user-visible string; harmless, mention in release notes.
- F-11 Nit: untracked docs/release/qpg96_sql/__pycache__/ (from importing the driver); delete before commit.
- F-12 Nit (test change): test_qpg88_writer_protection.test_the_census_reads_and_never_writes now allows SAVEPOINT/RELEASE/ROLLBACK/SET/RESET/CREATE/GRANT; constrained (CREATE/GRANT must name g88census_, SET whitelisted) and justified by D96-04, but any `CREATE ... g88census_...` statement would pass. Tighten to `CREATE ROLE "g88census_`.
- F-13 Minor (test gap, census D96-04): mutant M4f (delete the `isolation != "repeatable read"` refusal in census_gates.read_only_snapshot) SURVIVES test_qpg96_census_hardening.py (50 passed). Only the read-only half has a negative test. Add: monkeypatch READ_ONLY_SNAPSHOT_SQL = "SET TRANSACTION READ ONLY" -> expect CommandError "transaction_isolation".
- F-13b Minor (test gap): mutant M4i (drop the CREATEROLE refusal in held_writes) SURVIVES; only CREATEDB has a test row. Add ("ALTER ROLE {role} CREATEROLE", "the CREATEROLE attribute") to test_any_write_anywhere_refuses_the_census (needs a superuser grantor; local only).
- F-02 update: mutant M5b (delete the X-RapidAPI-Host pin in live_judge0_config) SURVIVES test_qpg96_canary_hardening.py (14 passed) -> the host pin is untested. Add parametrize row ({"JUDGE0_API_HOST": "judge0-extra.p.rapidapi.com"}, "unset JUDGE0_API_HOST"). Raised to Minor (test gap on a live-path guard).
- F-02 correction: M5b is an EQUIVALENT mutant — judge0_certification.host_problems already refuses any RapidAPI host outside CERTIFIABLE_RAPIDAPI_HOSTS = {judge0-ce.p.rapidapi.com} (L84, L180). The new pin is belt-and-braces; F-02 stays Nit (test row still recommended).

## Mutation results (F_tree copy, PG15, restored byte-exact; script F_work/f_mutate.py)
- M1-s10-override: KILLED rc=1 ['1 failed in 70.49s (0:01:10)']
- M2-elo-runtime: KILLED rc=1 ['1 failed in 1.13s']
- M2b-elo-runtime-del: SURVIVED rc=0 ['17 passed in 1.06s']
- M3-0069-reactivate: KILLED rc=1 ['1 failed, 4 passed in 15.15s']
- M3b-0069-note: KILLED rc=1 ['1 failed, 4 passed in 16.08s']
- M3c-0069-delete: KILLED rc=1 ['1 failed, 4 passed in 55.78s']
- M3d-0069-reverse-guard: KILLED rc=1 ['1 failed, 1 passed in 17.53s']
- M4-census-status: KILLED rc=1 ['1 failed, 45 passed in 26.50s']
- M4b-census-ledger: KILLED rc=1 ['1 failed, 37 passed in 21.00s']
- M4c-census-column: KILLED rc=1 ['1 failed, 25 passed in 8.07s']
- M4d-census-seq: KILLED rc=1 ['1 failed, 35 passed in 18.37s']
- M4e-census-ro-check: KILLED rc=1 ['1 failed, 42 passed in 32.76s']
- M4f-census-isolation: SURVIVED rc=0 ['50 passed in 49.67s']
- M4g-census-default-alias: KILLED rc=1 ['1 failed, 19 passed in 7.57s']
- M4h-census-schema: KILLED rc=1 ['1 failed, 46 passed in 50.47s']
- M4i-census-createrole: SURVIVED rc=0 ['50 passed in 58.14s']
- M5-canary-a2: KILLED rc=1 ['1 failed, 6 passed in 36.15s']
- M5b-canary-host: SURVIVED rc=0 ['14 passed in 12.71s']
- M5c-canary-provider: KILLED rc=1 ['1 failed in 2.34s']
- M5d-canary-metaphrase: KILLED rc=1 ['1 failed, 10 passed in 11.80s']
- M5e-canary-census-user: SURVIVED rc=0 ['43 passed, 1 skipped in 49.52s']
- M6-alias-census-forbidden: KILLED rc=1 ['1 failed, 16 passed in 1.26s']
Interpretation: 18 KILLED. Survivors: M2b equivalent (replaced `del` by a dead assignment); M4f and M4i = real test gaps (F-13, F-13b); M5b equivalent (host_problems already pins the CE host, F-02 Nit); M5e = canary CENSUS_USER blanking untested but fail-closed anyway (a census alias makes verify_campaign_target refuse: aliases must be exactly default+canary) -> Nit F-14.
L's canonical-exclusion tests are meaningful (M1 KILLED: removing the S10 override fails them); Elo runtime independence meaningful (M2 KILLED). 0069 trigger and reverse guard meaningful (M3, M3b, M3c, M3d KILLED).
- F-14 Nit (canary): CENSUS_USER blanking (A, lead) is untested (mutant M5e survives) but fail-closed regardless: a built census alias makes verify_campaign_target refuse (aliases must be exactly default + canary).
- Grants package cross-checks (TESTED LOCALLY): 10_roles_and_grants.sql == _preimage_ops.production_role_grants as a set (157 = 157 lines, 0 diff; F_work/f_grants_compare.py; to be re-run on the final tree after P's GR-200 edit, which only re-states a line the role already held). Static trigger check on the granted local DB (F_work/f_trigger_reads.py): for all 50 triggers, every learnlm_* role that can INSERT/UPDATE/DELETE the trigger's table holds SELECT on every groups_* table the (non-SECDEF) trigger function names: 0 gaps (generalises GR-200 beyond groups_oracleexecution).

## Full-suite runs on the worktree (snapshot taken 2026-12-24, before P/remediation edits)
- PG 15 (5432): 1 failed, 8159 passed, 34 skipped, 5 xfailed. The failure is test_qpg89_integration::test_an_unversioned_oracle_execution_needs_no_question_version_grant = the order-dependent GENERIC-plan case P has since pinned (plan_cache_mode); re-verify on the final tree.
- PG 17.11 (5434): stopped at maxfail 50 (4327 passed). ALL 50 failures are ENVIRONMENTAL: the grant tests CREATE/DROP cluster roles named learnlm_*_rw, and DROP ROLE failed with "N objects in database test_learnlm_g96_b_rehearsal / _x5 / _driver / test_learnlm_g96_f_neon" — the Neon-rehearsal databases hold grants to those cluster-wide roles. Not a code defect. I removed my own footprint (DROP OWNED BY every learnlm_* role inside test_learnlm_g96_f_neon only: 0 ACL entries, 0 default ACLs left). B's three rehearsal DBs still hold grants: the lead must have B run the same DROP OWNED BY inside each B database (no DB drop needed) before any PG 17.11 suite run, or the 5434 suite stays red. (Same hazard noted for any future rehearsal: use per-run role names or clean up.)

## Remediation verification (round 1)
- F-01 VERIFIED FIXED (lead): `MetadataNoGo(Refused)` + `refusal_result()` (scripts/qpg95_canary_campaign.py ~L168-182, cmd_metadata raise ~L1203, main ~L1385). NO-GO now prints "METADATA NO-GO - Judge0 was contacted (at most 7 unbilled metadata GETs, 0 submissions); nothing recorded in any database"; pre-request guards keep the old line. Exit code stays 2 for both (acceptable; documented by the text). Test asserts both strings.
- F-02 VERIFIED FIXED (lead): result mode pinned to POLL before any request (~L292-296); test rows added for stray JUDGE0_API_HOST and JUDGE0_RESULT_MODE=wait. Worktree run PG15: test_qpg96_canary_hardening + test_qpg95_canary_campaign + test_qpg89_integration = 63 passed, 1 skipped.
- Side note: my full-suite run created backend/LearnLM/media/ (test uploads; gitignored by .gitignore:22). Harmless; the lead may delete it before commit.

## Agent P review (files at 2026-12-25 snapshot F_tree2)
Reviewed: groups/question_versions.py L349-466 (RecordRefused, canonical_record_refusal, _recheck_under_the_question_lock, record_canonical); commands/version_record_canonical.py (preflight + RecordRefused -> CommandError); commands/question_versions.py (GR-199 --operator always); _preimage_ops.py ORACLE_LEGACY_ROLE_GRANTS (+SELECT groups_questionversion, GR-200); test_question_versions.py; test_qpg95_gr154_race.py test d; test_qpg89_integration.py (_record_as_probe pin); test_qpg96_pipeline_versions.py; test_qpg96_pipeline_lifecycle.py; SPARKLM_QPG96_FIVE_LANGUAGE_PIPELINE_MATRIX.md.
- GR-182 design is sound: the version's FK RI check (KEY SHARE on the question row, run as the table owner, so the version role needs no UPDATE) is fired early by `SET CONSTRAINTS ALL IMMEDIATE`; it conflicts with the FOR UPDATE that question_promote (L147) / question_demote (L160) hold (`select_for_update()` = FOR UPDATE, not NO KEY), and the following re-read is a new READ COMMITTED statement. Both orders serialise (P's two-connection tests; pg_locks-observed waits).
- Mutation (F_work/f_mutate_p.py, F_tree2, restored): P-M1 drop the re-check KILLED; P-M2 drop SET CONSTRAINTS IMMEDIATE KILLED; P-M4 restore production-only --operator KILLED; P-M5 drop the GR-200 line KILLED; P-M6 collapse the by-origin wording KILLED; P-M3 drop the start-of-transaction refusal SURVIVES = equivalent (the under-lock re-check refuses the same case; only the message suffix differs) -> Nit P-03.
- Test d (gr154) semantic change is legitimate: the QP-G95 assertion recorded a sibling on a now-trusted question (the D-03 hole GR-182 closes); the sibling-REJECT half is preserved as test_gr154_d2 (sibling recorded BEFORE promotion, still blocks publication "(identical content)"). Not a weakening.
- test_qpg89 pin (`plan_cache_mode = force_custom_plan`) narrows that test to the documented CUSTOM case; the GENERIC case is covered by test_gr200_generic_plan_needs_exactly_the_select (both production-list and without-SELECT variants). Acceptable; GR-200 generalisation also checked statically by F (0 trigger-read gaps over 50 triggers).
- Five-language lifecycle (MOCKED / TESTED LOCALLY): each language goes record -> certify/Oracle/gate on FakeJudge0 (local toolchains; pytest.fail, not skip, when a toolchain is missing) -> technical + educational review -> 3-person approval -> activation -> promotion -> publication -> eligibility -> serving (flag ON only inside the test). Asserts eligibility is false at every stage before publication, only the certified language is servable/gradable, other languages 409 before execution, submissions ineligible (S10). Honest labels.
- Canary-DB claims in the matrix doc VERIFIED read-only (learnlm_g95_canary, session default_transaction_read_only=on): 5 CERTIFY headers PASS on version 2, judge0-rapidapi @ judge0-ce.p.rapidapi.com, ids 92/63/62/50/54 with the documented runtimes, assurance MONITORED, explicit 5.0 s / 256000 KB; ledger runs CERTIFY x5 (cap 40), ORACLE python (28), QUALITY_GATE python (70); 0 reviews/approvals/activations; q1000000 DRAFT/UNVERIFIED. The "220 billed" figure is the lead's and was not re-derived by F.
- P-01 Minor (test gap): hidden-material isolation on the canonical served path is asserted only for Python (QP-G91 `leaked`, python harness). F added test_f_p_leak_five.py (F_tree2): for all five languages after the full chain, NextProblem + a graded Submit response contain no harness line and no non-starter reference line -> 5 passed. Recommend P adopt it (or extend `leaked` per language).
- P-02 Info: promotion does not require the promoted version to be the LATEST; with the recorder-first order (test_gr182_race_promotion_waits...) a newer unreviewed version can exist under a trusted question (recorded while UNVERIFIED). Consistent with d2 and with activation-based serving; GR-182 only forbids versions recorded AFTER trust. State it in the register.
- P-03 Nit: start-of-transaction refusal in record_canonical is redundant with the under-lock re-check (P-M3 equivalent); keep as fast-fail, no action.

## Remediation verification (round 2: B and D)
- F-05 VERIFIED FIXED (B): my repro test_f_repro_verify.py now FAILS on all three cases against the remediated verifier (empty host -> Refused "non-loopback host: --expect-host-prefix is required"; PGHOSTADDR/PGHOST popped). Driver: is_loopback("") False, LIBPQ_ENVIRONMENT (11 names, same as canary M-4) cleared, assert_connected_target() checks psycopg ConnectionInfo host/hostaddr client-side before preflight (qpg96_branch_migrate.py ~L88-145, L167, L239). Verifier equivalent (scripts/qpg96_neon_verify.py ~L190-251).
- F-06 VERIFIED (B): groups/test_qpg96_neon_package.py 55 passed on PG15 (worktree); 0 learnlm_*/g96* roles left on 5432 afterwards.
- F-11 VERIFIED: docs/release/qpg96_sql/__pycache__ gone.
- F-03 VERIFIED FIXED (D): repro test_f_repro_g96.py now refused by the census: (a) "connected role ... is a member of g96f_writer_..., reachable with SET ROLE"; (b) "session login ... itself holds (reachable with SET ROLE NONE): UPDATE on groups_question". census_gates.gate_census_role ~L431-485.
- F-04 VERIFIED FIXED (D): historical_content_census.handle refuses `--alias default` from settings alone (operator_aliases.looks_like_production: name neondb or neon.tech host; empty host is NOT production) before describe_target or any query.
- F-07 VERIFIED FIXED (D): identity_02 accepts op_<person>_census -> learnlm_census_ro and sets default_transaction_read_only=on, statement/lock/idle timeouts; qpg96_identity_check accepts --alias census and FAILs a login whose default_transaction_read_only != on.
- test_qpg88_writer_protection helper change (D) scrutinised: SET LOCAL ROLE -> SET LOCAL SESSION AUTHORIZATION so session_user == the throwaway SELECT-only role (needed now that the gate checks session_user). Legitimate emulation of a census login; statement allow-list updated accordingly; not a weakening (still asserts data statements are SELECT only). F-12 (tighten CREATE match) not addressed: Nit remains.
- New F-15 Nit (D docstring): gate_census_role says "PostgreSQL offers no SQL view of the authenticated role"; pg_stat_activity.usename IS that view (0062's identity trigger uses it). Optional hardening: refuse when usename != session_user. Census logins are never superusers, so Nit.
- New F-16 Minor (operational, fail-closed): the census role "must be a member of NO role" also refuses predefined/platform roles (pg_read_all_data, pg_monitor, Neon's neon_superuser if the role was created through the Neon console/API). Production's learnlm_census_ro origin is unknown, so the census may refuse on the branch. Not a safety problem (fails closed) — add a branch preflight query (`SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.roleid WHERE m.member='learnlm_census_ro'::regrole`) to 00_preflight / the census runbook so it is known before the authorised run.
- ENVIRONMENT BLOCKER for PG 17.11 evidence (not code): test_learnlm_g96_b_driver / _rehearsal / _rehearsal_x5 on 5434 still hold 216 shared dependencies each on cluster roles learnlm_* (pg_shdepend). Every 17.11 full-suite run will fail the grant tests (DROP ROLE ... objects depend on it) until B runs `DROP OWNED BY <every learnlm_* role>` inside each of those three databases (no drop of the database needed). My own DB is already clean.

## Remediation mutation probes (F_tree3 = worktree 2026-12-25 after all fixes; F_work/f_mutate_r.py) — 11/11 KILLED
- D-M4f-isolation: KILLED rc=1 ['1 failed, 47 passed in 35.09s']
- D-M4i-createrole: KILLED rc=1 ['1 failed, 37 passed in 16.28s']
- D-F03a-membership: KILLED rc=1 ['1 failed, 55 passed in 32.05s']
- D-F03b-session-writes: KILLED rc=1 ['1 failed, 57 passed in 32.11s']
- D-F03c-session-memberships: KILLED rc=1 ['1 failed, 58 passed in 34.24s']
- D-F03d-session-ledger: KILLED rc=1 ['1 failed, 59 passed in 38.14s']
- D-F04-early-default: KILLED rc=1 ['1 failed, 60 passed in 40.00s']
- D-F07-census-ro-check: KILLED rc=1 ['1 failed, 63 passed in 47.96s']
- B-F05-empty-host: KILLED rc=1 ['1 failed, 6 passed in 0.78s']
- B-F05-libpq: KILLED rc=1 ['1 failed, 37 passed in 18.67s']
- B-F05-connected: KILLED rc=1 ['1 failed, 22 passed in 5.93s']
- Migration/model consistency (F_tree3): makemigrations --check: No changes detected; groups leaf = 0069 only; MigrationLoader.detect_conflicts() = {}.
- Secret scan of the full diff + untracked files: only the test sentinel 'postgresql://op_x:SECRETPW@ep-x.neon.tech/neondb' (identity_check test). pyflakes: nothing new beyond pre-existing unused imports and the fixture re-export pattern.
- Read-only SQL executed locally (PG 17.11, test_learnlm_g96_f_neon): reset_00_inventory_readonly.sql, reset_90_verify_readonly.sql, 00_preflight_readonly.sql: rc 0, 0 errors.

## Round 3 checks
- PG 17.11 environment blocker CLEARED (lead): pg_shdepend now shows no learnlm_* dependency in any database on 5434 (query returned 0 rows).
- P-01 ADOPTED: groups/test_qpg96_pipeline_leak_five.py (worktree) 5 passed on PG 15 (db test_learnlm_g96_f15c).
- QP-G95/QP-G96 subset on PG 17.11 (5434, worktree after all remediation, db test_learnlm_g96_f1711b): groups/test_qpg96_*.py + test_qpg95_*.py + test_qpg88_writer_protection + test_question_versions + test_qpg89_integration + test_qpg90_operator_identity + test_qpg94_identity_production = 699 passed, 1 skipped, 0 failed.
- My final PG 15 FULL run was at 26% with 0 failures when I stopped it so it would not compete with the lead's final full suites (log F_work/final_pg15.log). The full-suite result is the lead's to record.
- Note: full-suite runs write backend/LearnLM/media/ (gitignored, .gitignore:22); delete before commit if wanted.

# FINAL VERIFICATION MATRIX
| ID | Sev | Area | Status | Evidence |
|---|---|---|---|---|
| F-01 | Minor | canary metadata NO-GO labelled "nothing written" | FIXED, VERIFIED | MetadataNoGo/refusal_result; test asserts both texts; 63 passed |
| F-02 | Nit | canary result mode / host test rows | FIXED, VERIFIED | POLL pin + 2 test rows; M5b was equivalent (host_problems) |
| F-03 | Minor | census gate missed SET ROLE / session-login writes | FIXED, VERIFIED | F repro now refused (a) and (b); mutants D-F03a..d KILLED |
| F-04 | Nit | default-alias refusal after queries | FIXED, VERIFIED | settings-only refusal first; D-F04 KILLED |
| F-05 | Minor | verifier/driver empty host + libpq env | FIXED, VERIFIED | F repro flips red x3; B-F05 x3 KILLED |
| F-06 | Minor | no tests for verifier/driver guards | FIXED, VERIFIED | test_qpg96_neon_package.py 55 passed PG15 |
| F-07 | Minor | no personal census login path | FIXED, VERIFIED | identity_02 census + RO defaults; identity_check --alias census; D-F07 KILLED |
| F-08 | Info | ADP keeps granting census SELECT on future tables | OPEN — owner decision | 20_census_revokes.sql documents re-run after sensitive migrations |
| F-09 | Minor | XAI radar still presents runtime/memory as learner evidence; README "never used as learner evidence" overstated | OPEN — register as residual (GR-190 scope = Elo) | coding_views._compute_xai ~L1606-1621; tensor_builder L38-39 |
| F-10 | Nit | Elo accepted-insight text changed | ACCEPTED — release note | elo_engine.py L64 |
| F-11 | Nit | docs __pycache__ | FIXED, VERIFIED | directory absent |
| F-12 | Nit | test_qpg88 CREATE allow-list loose | OPEN (Nit) | still `"g88census_" in statement` |
| F-13 | Minor | isolation-refusal untested | FIXED, VERIFIED | D-M4f KILLED (was SURVIVED) |
| F-13b | Minor | CREATEROLE refusal untested | FIXED, VERIFIED | D-M4i KILLED (was SURVIVED) |
| F-14 | Nit | canary CENSUS_USER blanking untested | ACCEPTED (fail-closed: alias set must be exactly default+canary) | M5e |
| F-15 | Nit | gate docstring: "no SQL view of the authenticated role" — pg_stat_activity.usename is one | OPEN (Nit) — optional hardening usename == session_user | census_gates.gate_census_role docstring |
| F-16 | Minor | "member of no role" may refuse a Neon/platform-created census role (fail-closed) | OPEN — add membership query to branch preflight/runbook before the authorised census | n/a (operational) |
| P-01 | Minor | hidden-material isolation asserted only for Python on canonical serving | FIXED (adopted), VERIFIED | test_qpg96_pipeline_leak_five.py 5 passed |
| P-02 | Info | promotion may proceed with a newer (pre-trust) version present | ACCEPTED — consistent with GR-154 d2 + activation-based serving; record in register | test_gr182_race_promotion_waits... |
| P-03 | Nit | start-of-transaction refusal redundant with under-lock re-check | ACCEPTED (fast-fail) | P-M3 equivalent |
| ENV | — | PG 17.11 suite blocked by rehearsal-DB grants on cluster roles | CLEARED (lead DROP OWNED BY) | pg_shdepend 0 rows |

# ASSESSMENTS
- Security & authorisation: no Blocker/Major. Canary live path pinned (CE host via host_problems + new pin, RapidAPI provider, default limits, POLL, grading language ids), two-key gates for execute and metadata, loopback-only DB, libpq env cleared, network allow-list; no key in outputs (test asserts). Census: read-only by role (no write anywhere incl. column-level, partitions, sequences, schema/db CREATE, CREATEROLE/CREATEDB, no role membership, session login checked), no ledger read, own REPEATABLE READ READ ONLY snapshot, `--alias default` refused on production-looking targets before any query, pre-0055 refused, status-aware servable. Neon package: nothing connects remotely by default; remote needs explicit prefixes; driver refuses wrong owner / unreviewed migrations / production prefix. QP-G95 protections (GR-155 writer gates, GR-156 aliases fail-closed, GR-159/195 token deny-lists, GR-160 custom-wrapper learner gate, GR-198 canary loopback) unchanged in code and green in the 17.11 subset.
- Operator identity / migration 0069 & DB integrity: constraint dropped, db_role unique for all time, append-only trigger refuses DELETE, re-point (user_id), rename (db_role), id/created_at change, note rewrite and re-activation; one-time revocation + note extension allowed; reverse refused while an account has >1 active login. Residuals (documented GR-113): TRUNCATE and owner trigger disable. Three-person rule compares STAFF ACCOUNTS (authoring_evidence.py ~L984, test_one_person_with_two_logins_cannot_review_and_approve). Rehearsed locally on exact PG 17.11: 0054 -> 0069 driver, 50 triggers, 21 functions, 4 SECDEF pinned, grants 20/20, identity_02/03/90 in a rolled-back transaction. makemigrations clean, single leaf, no conflicts. Static trigger-read check: 0 privilege gaps across 50 triggers for the 9 proved roles.
- Five-language lifecycle: MOCKED / TESTED LOCALLY only (FakeJudge0 + local toolchains): record -> certify/Oracle/gate -> technical + educational review -> 3-person approval -> activation -> promotion -> publication -> eligibility -> serving, per language; ineligible at every earlier stage; only the certified language served/graded; S10 keeps canonical submissions out of the learner model (L's tests meaningful: M1 KILLED); no harness/reference leakage in any language (P-01). LIVE JUDGE0 evidence = certification x5 (+ python Oracle/gate) on the LOCAL canary DB, verified read-only; nothing is production evidence.
- Elo (L): runtime/memory no longer affect the rating (M2 KILLED); no other numeric change; clamp unchanged.

# FILES REVIEWED (main ones, with focus lines)
scripts/qpg95_canary_campaign.py (L114-128, 199-310, 1076-1210, 1293-1395); groups/test_qpg96_canary_hardening.py; common/operator_aliases.py (L79-95, 185-310, 399-453); groups/census_gates.py (L225-end); groups/historical_census.py (L15-67, 140-150); commands/historical_content_census.py; groups/test_qpg96_census_hardening.py; groups/test_qpg88_writer_protection.py (L315-445); groups/migrations/0069_*.py (all); groups/models.py OperatorIdentity; groups/test_qpg96_operator_multi_login.py; scripts/qpg96_identity_check.py; groups/test_qpg96_identity_check.py; docs/release/qpg96_sql/*.sql (all 17) and qpg96_branch_migrate.py; scripts/qpg96_neon_verify.py; groups/test_qpg96_neon_package.py; groups/engines/elo_engine.py; groups/services.py (L860-990); groups/test_qpg96_elo_*.py; groups/question_versions.py (L349-466); commands/version_record_canonical.py, question_versions.py; _preimage_ops.py (L1245-1360); groups/test_qpg95_gr154_race.py (test d); groups/test_qpg89_integration.py (L300-325); groups/test_qpg96_pipeline_versions.py; groups/test_qpg96_pipeline_lifecycle.py; groups/test_question_versions.py; docs: README Elo sections, FEATURE_FLAGS, HISTORICAL_CENSUS_RUNBOOK (census commands), FIVE_LANGUAGE_PIPELINE_MATRIX, QUESTION_BANK_RESET_PLAN (+reset SQL executed read-only). Not reviewed in depth: frontend (no frontend change in the diff; frontend unit-test evidence is CI on the release PR, E-G96-03 open).

# REMAINING BLOCKERS
None in code. Outside the code (unchanged, OWNER APPROVAL REQUIRED): Neon branch rehearsal, production migration + grants/REVOKEs, census, identity logins/switch-on, any further Judge0 spend, Render/deploy/merge. Production census = NOT PERFORMED.

# FINAL VERDICT: CONDITIONAL PASS
No Critical/Blocker or Major finding is open; every Minor finding raised against A/B/C/D/L/P code was remediated and verified by repro flip + killed mutants. Conditions:
1. The lead's final FULL suites must be green on PG 15 and exact PG 17.11 on the final tree (my evidence: 17.11 QP-G95/G96 subset 699 passed; PG 15 full was 0 failures at 26% when stopped; the earlier PG 15 full had 1 order-dependent failure P has since pinned).
2. Register the open items: F-09 (XAI runtime residual / README wording), F-16 (census-role membership preflight on the branch), F-08 (default privileges; re-run 20 after sensitive migrations), P-02 (promotion of a non-latest version is by design), Nits F-10/F-12/F-15.
3. Every evidence label stays as written: MOCKED / TESTED LOCALLY / LIVE JUDGE0 (local canary DB, certification only); nothing here is NEON BRANCH or PRODUCTION evidence.
