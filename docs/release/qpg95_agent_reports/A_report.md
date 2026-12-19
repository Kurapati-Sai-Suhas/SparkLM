# QP-G95 Agent A report (GR-155 writer gates, GR-159 ledger tokens)

Status: DONE (GR-155 DONE, GR-159 DONE, D-01 DONE) — local only, nothing committed

## Milestone 0 — inspection [CODE]
- P1 (QP-G94 D-F1) is applied: `groups/question_versions.py` assigns `created_by_id=getattr(created_by, "pk", None)` at both sites (snapshot_legacy ~256, record_canonical ~388). Not redone.
- P2 (D-F2) is applied: `certify_language.gate_canonical_probe` gates `CANONICAL_COMMAND_PROBES['certify_language']` for `--record`/`--resume` before any Judge0 request; oracle_execute/quality_gate likewise.
- Blanket production refusals still present in: version_record_canonical (l.47), question_versions --apply (l.42), certify_language (l.106, both runners), educational_review_record (l.59).
- `question_versions --apply` has NO entry in CANONICAL_COMMAND_GRANTS.
- Production carries `ALTER DEFAULT PRIVILEGES neondb_owner -> tables -> learnlm_census_ro = SELECT` (docs/P2_7_RESEED_MIGRATION_BLOCKED.md §6): migration 0068 therefore auto-grants the census role SELECT on both ledger tables, INCLUDING the token column. GR-159 needs an explicit REVOKE.

## Milestone 1 — GR-155 implemented, new test green on PG 15 [CODE][TEST]
- `_preimage_ops.gate_canonical_writer(alias, command, allowed=, forbidden=)`: production = allow-list + COMPLETE `CANONICAL_COMMAND_PROBES[command]` + deny-list (message prefixed "<command> refused on production: "); non-production = complete probe.
- Wired into: version_record_canonical (--apply), question_versions (--apply; new `--operator`, REQUIRED on production; created_by attributed), certify_language (`gate_canonical_probe` now calls it; raised as GateFailure "refusing before any Judge0 request: ..."; `--runner local` refused on production outright, D3), educational_review_record (before --confirm/three-person checks; rule unchanged).
- NEW `CANONICAL_COMMAND_GRANTS['question_versions']` (= VERSION_ROLE_GRANTS, learnlm_version_rw, same 3 INSERTs) — proved.
- FIX (list wrong, proved by test): EDUCATIONAL_ROLE_GRANTS lacked `SELECT ON groups_question`; a REVISE/REJECT failed with "permission denied for table groups_question" AFTER its review row committed (follow-up report reads question.status). Added.
- FIX (gate hole, cross-cutting, NEW finding): `has_table_privilege` is FALSE for a column-only grant, so every deny-list entry `(table, None, INSERT|UPDATE)` missed column grants (e.g. `GRANT UPDATE (status) ON groups_question` passed VERSION_RECORD_FORBIDDEN / ORACLE_FORBIDDEN / ACTIVATION_FORBIDDEN ...). `gate_write_privilege` now also checks `has_any_column_privilege` for those entries. Three code comments that claimed the opposite were corrected.
- RED: new test file before the change: 25 failed, 1 passed (scratchpad a_red_writer_gates.txt). GREEN: 26 passed (PG 15).

## Milestone 2 — GR-159 implemented, new test green on PG 15 [CODE][TEST]
- `_preimage_ops`: `LEDGER_TABLES`, `LEDGER_TOKEN_COLUMN`, `LEDGER_EVENT_PUBLIC_COLUMNS` (explicit: every event column but `token`), `LEDGER_TOKEN_ROLES` = {oracle, certify}, `LEDGER_CENSUS_REVOKES`. `LEDGER_OPERATOR_GRANTS` now = SELECT run + column-level `SELECT (16 public cols)` on event + INSERT event; `LEDGER_OPERATOR_PROBE = privilege_probe(LEDGER_OPERATOR_GRANTS)` (table-level has_table_privilege(SELECT) is false for a column grant). `_LEDGER` (certify/oracle lists) unchanged: they keep the token (resume).
- `groups/judge0_ledger.py`: `Ledger(run, using, *, tokens=True)`; `tokens=False` = `.defer("token")`, token presence from `detail["token_held"]` (written by `Ledger.append` for every event that carries a token — presence only, never the value); `state()` uses presence; token-free view refuses `append` and refuses (LedgerError "predates") a run whose POST_ACCEPTED/POLLED lacks the marker (pre-QP-G95 rows) instead of guessing. `reconcile`, `abandon`, `describe` use the token-free view; `Ledger.open/resume/acquire` (billed roles) unchanged.
- `judge0_ledger` command: `show` token-free, LedgerError -> CommandError. Production gate unchanged (allow-list oracle|certify + probe + LEDGER_OPERATOR_FORBIDDEN). Append-only + JUDGE0_LEDGER_IMMUTABLE untouched.
- Production census hazard: default privileges grant learnlm_census_ro SELECT on 0068 tables (token incl.) -> `REVOKE ALL ON groups_judge0ledgerrun/groups_judge0ledgerevent FROM learnlm_census_ro` (LEDGER_CENSUS_REVOKES), proved by test both ways.
- NEW `groups/test_qpg95_ledger_access.py`: 20 passed (PG 15).
- RED (temporary replay file, deleted): base 53f1c6f operator list -> operator role CAN read token (assert fails); base full-row reads -> token-free view returns token values (assert fails); census without REVOKE -> reads token (assert fails). 3/3 failed as expected.
- NOTE: `judge0_ledger.py` `Ledger.append` (a write path) was touched only to add the presence marker in `detail`; flagged for the lead.

## Milestone 3 — docs + D-01 [CODE][TEST]
- PG 15 targeted regression (grants_canonical/locking/cutover/validation, identity_production, review_fixes, judge0_ledger, qpg91_judge0_certify, question_versions, qpg95 writer_gates + ledger_access): **240 passed** (before D-01).
- `docs/PRODUCTION_ROLES_AND_GRANTS.md`: dated QP-G95 header note; role matrix rows (version, educate); new §3.1 ledger-token access + census hazard; §4 SQL: educate `SELECT ON groups_question`, oracle redundant column line noted, census `REVOKE ALL` on both ledger tables + ledger access check query; new §7.1 (P3/GR-155 done, list fix, gate hole). QP-G94 §7/§8 kept as history; §8.1 results added at the end.
- D-01 (Agent D, lead request) APPLIED in educational_review_record: `lock_version_for_educational_review` (version + identical-content siblings, ascending) for EVERY decision inside the write transaction (previously ACCEPT only). Test `test_every_educational_decision_locks_its_identical_content_siblings[reject|revise|accept]`: another non-pooled session holds 47033 on a sibling id; under lock_timeout 300ms every decision is refused, state byte-identical. RED: with the ACCEPT-only lock restored, [reject] and [revise] FAIL, [accept] passes; fix restored.
- Test-infra note: the test DB settings use a psycopg pool; a hand-made holder connection must drop `OPTIONS['pool']` (else it borrows from the pool and can return a session lock to it). An earlier run of my test hung for that reason and was killed (no other DB touched); the DB was recreated with --create-db.

## Proposed patches for files I do not own (lead)
1. `docs/JUDGE0_RUNNER.md:37` row "Production database (existing G12 rule, both runners) | `refused on production`" -> "Production database (GR-155, QP-G95) | `--runner judge0 --record/--resume`: refused unless the role is `learnlm_certify_rw` holding the full `CANONICAL_COMMAND_GRANTS['certify_language']` list and none of `CERTIFY_FORBIDDEN` (message `certify_language refused on production: ...`), before any request; `--runner local`: always refused on production (D3)".
2. `docs/LEGACY_APPROVAL_CUTOVER.md:19` (P3 row): status -> "**Done (QP-G95, GR-155):** all three (and certify_language) pass `ops.gate_canonical_writer`; `question_versions --apply` needs `--operator` on production. Production still needs the roles (PRODUCTION_ROLES_AND_GRANTS §4) and owner authorization."
3. `docs/release/SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md:42` (`learnlm_certify_rw` row): replace "(exact list to be derived ...)" and "refused on production until it exists" with "exact list: PRODUCTION_ROLES_AND_GRANTS.md §4; certification writes pass the production gate only through this role". ALSO add a step right after applying migration 0068: `REVOKE ALL ON groups_judge0ledgerrun FROM learnlm_census_ro; REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;` (GR-159; default privileges otherwise expose ledger tokens to the census role).
4. Register: GR-155 -> "Closed locally (QP-G95 Agent A): real production gates; proved by test_qpg95_writer_gates on PG 15 + 17.11. Production use still needs roles + owner authorization." GR-159 -> "Closed locally: token readable only by certify/oracle lists; judge0_ledger token-free; census REVOKE documented (must be RUN after 0068)." NEW finding (suggest next free GR, Major): "deny-list entries `(table, None, INSERT|UPDATE)` did not see column-level grants (has_table_privilege); fixed in `gate_write_privilege` (has_any_column_privilege)". NEW (Minor): "EDUCATIONAL_ROLE_GRANTS lacked SELECT groups_question: REVISE/REJECT failed after its row committed; fixed". D-01 closed.
5. Lines citing GR-155 as open (`docs/release/SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md:30,34,89`, `..._OWNER_DECISION_AND_BUDGET_CHECKLIST.md:80`, `..._READINESS_REPORT.md:142`): mark "code gate done locally (QP-G95)"; production remains NO-GO for the other reasons.
6. Optional: `groups/test_qpg91_judge0_certify.py::test_production_is_still_refused` still passes (message now "certify_language refused on production: connected as '<superuser>' ... not an authorized role"), but its name is stale; suggest renaming to `test_production_refuses_a_role_outside_the_certify_allow_list` and matching `"not an authorized role"`.
7. Optional hardening: `groups/census_gates.gate_read_only` could report SELECT on `groups_judge0ledgerevent.token` as a violation for the census role.

## Final results [TEST]
| Server | Scope | Result |
|---|---|---|
| PG 15 :5432 | targeted: qpg94 grants_canonical/locking/cutover/validation, identity_production, review_fixes, judge0_ledger, qpg91_judge0_certify, question_versions, qpg95 writer_gates + ledger_access | 240 passed (pre-D-01) + D-01 tests 5/5 |
| PG 17.11 exact :5434 | same set incl. D-01 | **243 passed** |
| PG 15 :5432 | FULL `groups` (integrated tree incl. other agents' WIP) | **7055 passed, 6 skipped, 4 xfailed, 0 failed** (43m35s) |
New tests: groups/test_qpg95_writer_gates.py = 29 (26 + 3 D-01 params); groups/test_qpg95_ledger_access.py = 20. PG 17.12 not run.

## Files changed (Agent A)
- backend/LearnLM/groups/management/commands/_preimage_ops.py (gate_canonical_writer; question_versions list; EDUCATIONAL list +SELECT question; ledger column constants, LEDGER_OPERATOR_GRANTS column-level, LEDGER_OPERATOR_PROBE derived, LEDGER_TOKEN_ROLES, LEDGER_CENSUS_REVOKES; gate_write_privilege column-level deny fix + corrected comments)
- .../commands/version_record_canonical.py, question_versions.py (+--operator), certify_language.py, educational_review_record.py (gate + D-01), judge0_ledger.py (token-free show)
- backend/LearnLM/groups/judge0_ledger.py (tokens=False view, presence marker in append, token-free reconcile/abandon/describe)
- backend/LearnLM/groups/test_qpg94_grants_canonical.py (FORMER_BLANKET_REFUSAL, test_no_writer_refuses_production_outright, question_versions in ALLOW_LISTS/gates)
- NEW backend/LearnLM/groups/test_qpg95_writer_gates.py, test_qpg95_ledger_access.py (CRLF, no BOM, `git add -N` done)
- docs/PRODUCTION_ROLES_AND_GRANTS.md (dated QP-G95 header, §3 rows, §3.1, §4 SQL, ledger check, §7.1, §8.1)

## Residual risks
- [ASSUMPTION] No pre-QP-G95 ledger rows exist on production (0068 not deployed). If any did, the token-free view refuses them ("predates") rather than misclassifying; the token view still reads them.
- The census REVOKE is a manual step after 0068; nothing enforces it at runtime (suggested census_gates hardening, patch 7). Neondb_owner (the web/app connection) can read everything incl. tokens; no separate web role exists.
- In production `judge0_ledger` still runs as oracle/certify roles (which hold the token); the token-free guarantee is in code + the command's proved list. A dedicated token-free operator role is possible from LEDGER_OPERATOR_GRANTS but was not introduced.
- The gate_write_privilege strengthening is global; full suite is green, but any future role holding a column-level INSERT/UPDATE on a table its deny-list names table-level will now be refused (intended).
- `question_versions --apply`, `version_record_canonical --apply` and `certify_language --record` have no `--confirm` on production (unchanged behaviour; oracle_execute --execute likewise). Consider adding.
- Nothing here is Judge0 evidence; all provider traffic is FakeJudge0.
