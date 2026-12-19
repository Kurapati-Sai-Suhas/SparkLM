# QP-G95 Agent D: Phase 2 independent adversarial review of the integrated tree

**Tree:** `wt-qpg95`, `git diff 53f1c6f` plus the intent-added files: 43 files, +6,141/−300.
**Method:**
- I read the diffs and the code paths they touch. I did not rely on the agents' reports.
- Repro work is done only in a copy, `scratchpad/g95/R_tree` (a tar copy of `backend/LearnLM` and `docs`). Nothing in the worktree was edited.
- **Docker:** it was down for part of this review. The DB repros (R-1, R-2) ran after the lead reported the containers up, on my own `test_learnlm_g95_d*` databases.

## Verdict
**No Blocker and no Major finding.**
- GR-155 writer gates, GR-159 token handling, GR-156 aliases, GR-160 custom wrappers, D-01 and the D-02 fix all do what they claim on the paths I traced.
- The findings are 4 Minor and 6 Nit. They are hardening, documentation and release-checklist gaps. None of them is a live bypass.

---

## 1. Re-run of the GR-154 race tests on the integrated tree [TEST]
`groups/test_qpg95_gr154_race.py` was run on fresh DBs (`test_learnlm_g95_dr5432`, `test_learnlm_g95_dr5434`) with the D-01 lock and the D-02 fix integrated:

| Server | Result |
|---|---|
| PG 15.4 (:5432) | **8 passed** |
| exact PG 17.11 (:5434, `17.11 (Debian 17.11-1.pgdg13+2)`) | **8 passed** |

The former strict-xfail D-02 test now passes; the lead removed its marker. All five two-connection races still serialise on advisory lock (47033, version).

---

## 2. Findings (severity-ranked)

### M-1 (Minor): GR-159 is enforced by grant lists and tests only; no production gate refuses a role that can read the token
- **Evidence [CODE].**
  - `LEDGER_TOKEN_COLUMN` and `LEDGER_TOKEN_ROLES` (`_preimage_ops.py:1041, 1056`) appear in no deny-list.
  - `gate_write_privilege` would check a column-level SELECT entry via `has_column_privilege` (`_has_privilege`, `:1548-1557`), but no `*_FORBIDDEN` list names `("groups_judge0ledgerevent", "token", "SELECT")`.
  - So the version, educate, approve, activate, promote and status roles each pass their production gate even if they hold `SELECT` on the ledger, token included. The default-privileges hazard (§3.1 of the grants doc) is exactly how that would happen.
  - The table-level SELECT case is no different: no deny-list names ledger SELECT at all.
  - The only protection is the owner running the §4 REVOKE plus the post-grant SQL check.
- **Least-risky fix** (one constant, appended to existing tuples; no role holds it today, so no proved list changes):
  ```python
  #: GR-159: only LEDGER_TOKEN_ROLES may read a provider token.
  LEDGER_TOKEN_DENY = (("groups_judge0ledgerevent", "token", "SELECT"),)
  ```
  - Append it to `VERSION_RECORD_FORBIDDEN`, `EDUCATIONAL_REVIEW_FORBIDDEN`, `APPROVAL_FORBIDDEN`, `REVIEW_RECORD_FORBIDDEN`, `ACTIVATION_FORBIDDEN`, `PROMOTION_FORBIDDEN` and `STATUS_TRANSITION_FORBIDDEN`.
  - Do NOT append it to CERTIFY / ORACLE / QUALITY_RUN / LEDGER_OPERATOR.
  - Add one test: each of those roles, with `GRANT SELECT ON groups_judge0ledgerevent` added, is refused by its gate.
  - The census role has no gate (read-only report), so the REVOKE plus the §4 check query remain its only control. Say so in §3.1.

### M-2 (Minor): a bad operator-alias variable in the web service's environment takes the whole site down at settings load, and the deploy preflight does not check for it
- **Evidence [CODE].**
  - `settings.py` (new tail) calls `DATABASES.update(build_operator_aliases(os.environ, default_user=...))`. Any present-but-invalid `<ALIAS>_*` or `CANARY_*` raises `OperatorAliasError` (ImproperlyConfigured) at import, for the web process too.
  - New refusals that did not exist before QP-G95 include:
    - a legacy-mode `<ALIAS>_USER` equal to the web login or `neondb_owner`;
    - an invalid port;
    - `VERSION_USER`, `CERTIFY_USER`, `EDUCATE_USER` or `ACTIVATE_USER` without `_ROLE`;
    - any `CANARY_USER` pointing at a `neon.tech` host.
  - `docs/OPERATOR_IDENTITY.md:279` and FEATURE_FLAGS warn against such variables. The production preflight §1 (Render checks) does not list them, and Render's current environment is unknown to us.
- **Fix (docs only).** Add to `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md` §1 (and the QP-G95 closure checklist):
  > 5. Render: no `<ALIAS>_*` variable (REMEDIATE, PREIMAGE, HIDDENTEST, CONTRACT, BOILERPLATE, ORACLE, APPROVE, PROMOTE, STATUS, VERSION, CERTIFY, EDUCATE, ACTIVATE) and no `CANARY_*` variable is set on the web service. Since QP-G95 (GR-156) a partial or invalid one stops settings from loading, which takes the site down on deploy.

### M-3 (Minor): GR-160 changes the grader identity, which stales every legacy quality run, approval and legacy snapshot recorded before QP-G95; this is not documented
- **Evidence [CODE].**
  - `execution_identity.harness_generator_digest()` now also hashes the source of `build_learner_executable` and `learner_wrapper_refusal` (diff at `execution_identity.py:237-239`).
  - That digest is `authoring_evidence.grader_identity()` (`authoring_evidence.py:162-171`), so it is bound into every legacy QualityRun binding (GR-112: "a comparator change stales every run").
  - It is also the manifest `harness_generator_digest` of every legacy snapshot (`question_versions.py:153, 168`).
- **Consequences:**
  - every legacy quality run and approval recorded before QP-G95 is refused as stale;
  - every existing legacy snapshot stops matching live content, so the next `question_versions --apply` creates a new version for every question even though its content did not change;
  - every later edit of those two functions does the same.
- Production holds no versions or version-bound approvals (GR-130), so production trust is unaffected. Local rehearsal databases (QP-G92/G94) and the cutover sizing are affected.
- Fail-closed, and arguably correct. But neither CUSTOM_WRAPPERS.md nor the closure report says it.
- **Fix (docs).** Add to `docs/CUSTOM_WRAPPERS.md` "Impact":
  > - [CODE] The learner gate is part of the grader identity (`execution_identity.harness_generator_digest`, GR-112). Every legacy quality run, approval and legacy snapshot recorded before QP-G95 is therefore stale: re-run the gate and re-approve, and expect `question_versions --apply` to record one new version per question even though its content did not change. Production holds none yet (GR-130). Editing `build_learner_executable` or `learner_wrapper_refusal` later has the same effect.

  Add the same line as a register note under GR-160.

### M-4 (Minor): the canary's database guards do not cover libpq's own environment
- **Evidence [CODE].**
  - `scripts/qpg95_canary_campaign.py`:
    - `check_arguments` pins `--host` to loopback names (`:192`);
    - `NetworkGuard` covers Python sockets only, and its docstring (`:285-287`) says libpq "is pinned to loopback by the argument guard";
    - `isolate_environment` (`:233-272`) blanks provider keys and alias USERs, but not `PGHOSTADDR`, `PGSERVICE`, `PGSERVICEFILE`, `PGOPTIONS`, `PGSSLMODE` or `PGPASSFILE`.
  - libpq gives `PGHOSTADDR` precedence over name resolution of `host`. So a shell with `PGHOSTADDR` set connects `_maintenance()` (`:362-366`) and both Django aliases to THAT address while every Python check sees `127.0.0.1`.
  - `prepare` would then `CREATE DATABASE` plus the marker on that server, and every later marker check passes, because the script wrote the marker itself.
  - `common/operator_aliases.py` has the same blind spot. `_production_reasons` (`:268-281`) mentions PGHOST for an empty host but not PGHOSTADDR. `PGOPTIONS` could also inject `-c role=…`.
  - Practical risk is low. It needs a deliberately or accidentally exported `PGHOSTADDR`, and Neon would refuse a connection without its endpoint SNI. Even so, the stated guarantee does not hold.
- **Least-risky fix:**
  1. In `isolate_environment`, blank the libpq variables:
     ```python
     for name in ("PGHOSTADDR", "PGHOST", "PGSERVICE", "PGSERVICEFILE",
                  "PGOPTIONS", "PGSSLMODE", "PGDATABASE", "PGUSER", "PGPORT"):
         os.environ.pop(name, None)
     ```
  2. In `verify_campaign_target`, after the marker check, assert the server address:
     ```python
     cursor.execute("SELECT inet_server_addr()")
     addr = cursor.fetchone()[0]
     if addr is not None and not ipaddress.ip_address(str(addr)).is_loopback:
         raise Refused(f"alias '{name}' is connected to a non-loopback server")
     ```
     `inet_server_addr()` is NULL over a Unix socket.
  3. Optionally, in `operator_aliases.assert_non_production`, refuse when `PGHOSTADDR` or `PGSERVICE` is set in the environment.
- **Repro:** R-2, confirmed (section 4).

### N-1 (Nit): `docs/PRODUCTION_ROLES_AND_GRANTS.md` still contains contradicted text
- **§3 "Ledger operator decisions" paragraph (base L48, unchanged)** still says `LEDGER_OPERATOR_GRANTS` "is SELECT on the two ledger tables". Since GR-159 it is SELECT on the run table plus column-level SELECT on every event column except `token`, as the new §3.1 says. Replacement:
  > … both roles' lists already include `LEDGER_OPERATOR_GRANTS`: SELECT on `groups_judge0ledgerrun`, column-level SELECT on every `groups_judge0ledgerevent` column except `token` (GR-159, §3.1), and INSERT on `groups_judge0ledgerevent`.
- **§8.1** reports "PG 15 … **240 passed** (before D-01); D-01 tests 5/5" next to "PG 17.11 … **243 passed**". These are two different trees; re-run PG 15 on the integrated tree and report one number.
- **The old §7 heading "Code changes still needed"** is history now. Rename it "QP-G94 code changes (history; all applied except P4, done in QP-G95)".

### N-2 (Nit): the canary's "no token" ledger reads load the token column
- `scripts/qpg95_canary_campaign.py`: `_terminal_kind` (`:664-669`, `.first()` on events) and `cmd_status` (`:1058-1063`, iterating COMPLETED events) select full event rows, `token` included. Only the `Ledger` view is token-free (`_ledger`, `:656-661`).
- Nothing is printed. Locally the script runs as superuser, so this is not a disclosure, but it contradicts "ledger summary (no token)".
- **Fix:** add `.only("kind")` / `.only("run_id", "detail")`, or `.defer("token")`, to those two querysets.

### N-3 (Nit; carried over from Phase 1 D-03): `version_record_canonical` still refuses ORACLE_VERIFIED only in an unlocked pre-check, and the message says "as a legacy question"
- `version_record_canonical.py`: the trust check is unchanged.
- Race test d shows a version recorded on a question that had become ORACLE_VERIFIED; the version is not activated, so trust is unaffected.
- **Fix:** word the message by origin:
  > question N is ORACLE_VERIFIED; record a new version only after `question_demote`, or convert a legacy question through S11
- Optionally re-check under `SET CONSTRAINTS ALL IMMEDIATE` inside `record_canonical`.

### N-4 (Nit): `question_versions --apply` without `--operator` still writes unattributed versions on non-production databases
- `question_versions.py`: `--operator` is required only on production. The canary and rehearsals run as a superuser, where `created_by` is NULL.
- Acceptable locally. Consider requiring `--operator` everywhere for symmetry with `version_record_canonical` (which always requires it).

### N-5 (Nit): `certify_language`'s refusal type changed
- `gate_canonical_probe` now re-raises `ops.GateFailure` instead of `CommandError`.
- Both surface as a command failure. A script that catches only `CommandError` around `certify_language` (the canary's `cmd_execute`, `:1003`) would classify a production-gate refusal as an unexpected error, exit 3, instead of REFUSED, exit 2.
- On the canary this cannot happen: it is never production, and the non-production path still raises `GateFailure` only when a grant is missing.
- **Fix:** catch `(CommandError, ops.GateFailure)` in `cmd_execute`. Alternatively, make `gate_canonical_probe` raise `CommandError` from `GateFailure`, as before, and keep the message.

### N-6 (Nit): the census-REVOKE window
- Between applying 0068 and running the §4 REVOKE, `learnlm_census_ro` can read the ledger.
- No token exists on production until a campaign runs there, so this is harmless only if the REVOKE comes before any production Judge0 run.
- The runbook row says "Right after migration 0068". Add:
  > and before any production `certify_language` / `oracle_execute` / `quality_gate` run

---

## 3. Checked and found sound [CODE unless marked]
- **GR-155 gates.**
  - `gate_canonical_writer` (`_preimage_ops.py`, new) runs before any read, write or provider call in `version_record_canonical --apply`, `question_versions --apply`, `certify_language --runner judge0 --record|--resume` and `educational_review_record`.
  - On production it applies: allow-list role → complete `CANONICAL_COMMAND_PROBES` (reads included) → deny-list.
  - `certify_language --runner judge0` without `--record`/`--resume` returns "DRY RUN — no request made" before `observe()`, so I found no ungated POST or GET path.
  - `--runner local` is refused on production even as a dry run (D3).
  - The only pre-gate step is `resolve_operator` (an `auth_user` read), which is harmless.
- **Column-grant gate fix.**
  - A table-level INSERT/UPDATE deny entry now also refuses `has_any_column_privilege`. I checked every deny-list that carries a table-level INSERT/UPDATE entry for one of its own role's column grants: status, promote/demote, activate, approve, oracle, and the four repair lists. All of them use column-scoped entries where the role writes columns.
  - So no production role is newly refused; this agrees with the lead's role-gate tests.
- **`EDUCATIONAL_ROLE_GRANTS`** gains only `SELECT ON groups_question`, read-only, needed by the post-commit REVISE/REJECT report. No write is added.
- **D-01:** the lock is now taken for every decision, inside the transaction, ascending over siblings. Deadlock-free, because the trigger re-lock is re-entrant. The race tests pass (section 1).
- **D-02:** `runtime_identity --check` now fails on a missing or non-numeric maximum and prints both maxima. `--record` still refuses only on "exceeds", which is unchanged behaviour.
- **GR-159 ledger.**
  - `Ledger(tokens=False)` defers `token` and never touches `event.token`.
  - `append` refuses on a token-free view.
  - The marker `detail["token_held"]` is written exactly when a token is present.
  - POST_ACCEPTED and POLLED always carry a token (`execution_provider.submit`: SUBMIT_ACCEPTED only with a token; POLLED only after a token), so the "predates markers" refusal cannot fire on QP-G95 runs.
  - `reconcile`, `abandon`, `describe` and `show` are token-free, and INSERTs return only `id`.
  - The token never enters `detail` (RESULT details are sanitized).
- **GR-156 aliases.**
  - There is no fallback to `default`.
  - Personal mode requires the role to equal the alias's service role, the user to be a person's login (not `learnlm_*`, not the web login, not `postgres`/`neondb_owner`), a password and a host, rejects a pooler host, and defaults sslmode to `require`.
  - `-c role=` injection is blocked by the `IDENTIFIER` regex.
  - One personal login may serve only one alias.
  - The four new aliases refuse legacy mode.
  - Errors name variables only, and `repr` redacts USER, PASSWORD, HOST and NAME.
  - `sparklm_test_isolation` blanks every alias variable, CANARY_* included.
  - `assert_non_production` requires `default` and `canary` to be the same non-production database.
- **GR-160 custom wrappers.**
  - Every learner execution path goes through `build_learner_executable` or the predicate: Run (`coding_views.py:880-896`), Submit (pre-check before the idempotency claim, `:1038-1050`, and again inside `GradingService.grade` via `_grade_within`), the agent (via `grade`), and the NextProblemView language block.
  - `wrapper_for` uses the same spelling resolution in the predicate and in the builder, so there is no alias-spelling bypass.
  - The predicate fails closed on an exception.
  - Refusal bodies carry no wrapper text, digest or case. The log records only a 16-hex-character digest prefix.
  - The other `_build_executable` callers are authoring internals only (oracle, reseed_example_check, execution_identity).
- **Canary script.**
  - Execute requires both the phrase and `SPARKLM_CANARY_LIVE=1`, checked twice: in `check_arguments` and in `cmd_execute`.
  - The ceiling counts possibly-billed spend plus the full reserve of unfinished runs. Caps sum to exactly 298.
  - New runs are refused while an unfinished, COMPLETED or ABANDONED run of the same stage exists.
  - It never decides on its own.
  - `.env` is not read; the Judge0 key is kept only for `execute`.
  - The registry entry (`question_writers.py`) is present.

## 4. Repro results (R_tree copy only) [TEST]
The file is `scratchpad/g95/R_tree/backend/LearnLM/groups/test_d_review_repro.py`, run after Docker came back. It uses its own DBs, `test_learnlm_g95_drv5432` and `test_learnlm_g95_drv5434`, with `--create-db` and `transaction=True`.
- **PG 15.4:** 8 passed. **Exact PG 17.11:** 8 passed. Here "passed" means each gap is CONFIRMED and each proposed fix works.
- **R-1 (M-1), confirmed.** Each test builds a real NOINHERIT person login with `-c role=` and a NOLOGIN service role. That role holds its complete production list plus `GRANT SELECT ON groups_judge0ledgerevent`, so `has_column_privilege(token)` is true.
  - For every non-token gate (version_record_canonical, educational_review_record, question_approve, activate_version, question_promote, question_status), `gate_write_privilege(required=probe, forbidden=deny)` **passes today**.
  - With `deny + (("groups_judge0ledgerevent","token","SELECT"),)` the same gate refuses (`GateFailure` naming the token).
  - Without the extra grant, the proposed entry still passes, so no proved list is affected.
  - `gate_canonical_writer(..., 'version_record_canonical', ...)` in production mode (the test DB named production, allow-list = the service role) also passes with token access.
- **R-2 (M-4), confirmed with no network attempt.**
  - With `PGHOSTADDR=203.0.113.7` exported, the canary's `check_arguments(db=learnlm_g95_canary, host=127.0.0.1)` and `operator_aliases.assert_non_production` both accept.
  - libpq's connection defaults (`psycopg.pq.Conninfo.get_defaults()`) carry `hostaddr=203.0.113.7`, so libpq would connect to that address while every Python check sees loopback.
  - No connection was opened.

## 5. Files
- Written: `scratchpad/g95/agents/D_review.md` (this file) and `scratchpad/g95/R_tree/backend/LearnLM/groups/test_d_review_repro.py`, the only addition to the copy. To adopt R-1 as a regression test, move it into `groups/test_qpg95_ledger_access.py` (Agent A's file) once M-1's fix lands, with the "passes today" assertion inverted.
- Worktree untouched in Phase 2.
