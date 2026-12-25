# SparkLM QP-G96: operator identity, production plan (Agent C)

**Status: PREPARED, NOT RUN.** Nothing here has touched Neon, production, Render or Judge0. No login was created anywhere except throwaway roles inside local test transactions that were rolled back. `SPARKLM_OPERATOR_IDENTITY` stays **OFF** (unset). Every production or Neon step below is **OWNER APPROVAL REQUIRED** and **NOT RUN**.

Evidence labels: TESTED LOCALLY · MOCKED · LIVE JUDGE0 · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN.

Inputs: `docs/OPERATOR_IDENTITY.md` (§4 and §7), `common/operator_aliases.py`, `groups/operator_identity.py`, migration `0062_operator_identity` (and the guarded columns added in 0065 and 0068), `models.OperatorIdentity`, the `_preimage_ops` allow-lists, `docs/PRODUCTION_ROLES_AND_GRANTS.md`, and `scripts/qpg95_canary_campaign.py` (the canonical chain).

Deliverables:

| File | What it is | Evidence |
|---|---|---|
| `docs/release/qpg96_sql/identity_00…07, 02b, 90 *.sql` | The owner's SQL, in order (§6). Placeholders only; no password anywhere. | TESTED LOCALLY: rehearsal on PG 17.11 inside a rolled-back transaction (§8) |
| `backend/LearnLM/scripts/qpg96_identity_check.py` | A read-only per-alias check, run by each person on their own machine (§5) | TESTED LOCALLY: PG 17.11 and 15.4 |
| `backend/LearnLM/groups/test_qpg96_identity_check.py` | 28 tests: the script, plus fallbacks F1 and F2 and the PG 16+ grant form | TESTED LOCALLY |

---

## 1. Summary for the owner

1. **The mechanism is ready to be configured.** Every operator alias supports personal mode: the person's own `NOINHERIT` login, on the direct endpoint, with `-c role=<service role>`. The SQL that creates the logins, maps them and switches enforcement on is written, idempotent where possible, and was rehearsed locally on the exact production version (17.11).
2. **C-01 is fixed by option A, implemented locally and PENDING OWNER REVIEW.** Migration 0062 allowed one active login per staff account. The alias settings require one login per function: the approver needs four logins and the author three. The lead chose option A. Migration `0069_qpg96_operator_identity_multi_login` drops the constraint, keeps `db_role` unique for all time, and makes the mapping append-only in the database (§3). It is TESTED LOCALLY on PG 15 and exact 17.11, with RED shown first. It must be deployed (Render runs `migrate` on deploy) before identity_03 can map a person's second login. identity_03 and identity_06 check for it.
3. **Neon is unverified.** It is not yet known whether Neon's direct endpoint honours the startup option `-c role=`. §4 gives the exact test and two fallbacks, both proved locally. F1 needs a small, reviewed code change. F2 needs none if Neon drops the option silently.
4. **Operator machines only.** No `<ALIAS>_*`, `CANARY_*` or `SPARKLM_OPERATOR_IDENTITY` variable may ever be set on Render (QP-G95 GR-185, GR-196, preflight item 5). A partial alias set stops the web service from starting.

---

## 2. Audit of the thirteen operator aliases and the canary (task 1)

> **Update (QP-G96, after review F-07):** a fourteenth, read-only alias `census` (`CENSUS_*`, service role `learnlm_census_ro`) now exists (D96-01); `scripts/qpg96_identity_check.py` and `identity_02_person_logins.sql` accept it.

Source: `common/operator_aliases.SERVICE_ROLES`, the `ALLOWED_*_ROLES` that each command gates on, and the 0062/0065/0068 triggers (16 guarded actor columns; counted locally on 17.11 by `identity_00` §9).

| Alias | Service role | Commands (allow-list) | Guarded actor written | Mode | Needed for the first canonical certification? |
|---|---|---|---|---|---|
| `version` | `learnlm_version_rw` | `version_record_canonical --apply`, `question_versions --apply` (VERSION) | `QuestionVersion.created_by` | personal only | **yes** (author) |
| `oracle` | `learnlm_oracle_rw` | `reference_create`, `reference_review`, `oracle_execute`, `quality_gate --record`, `judge0_ledger` (ORACLE, LEDGER_OPERATOR) | `ReferenceSolution.approved_by`, `QualityRun.recorded_by`, ledger `recorded_by` | personal or legacy | **yes** (author; reference reviewer) |
| `certify` | `learnlm_certify_rw` | `certify_language --runner judge0 --record/--resume`, `judge0_ledger` (CERTIFY, LEDGER_OPERATOR) | `LanguageCertification.recorded_by`, ledger `recorded_by` | personal only | **yes** (once per language and runtime identity, not per question) |
| `approve` | `learnlm_approve_rw` | `question_review_record` (technical reviewer), `question_approve` (approver) (APPROVAL) | `QuestionReview.reviewer`, `QuestionApproval.approved_by` | personal or legacy | **yes**, for two different people |
| `educate` | `learnlm_educate_rw` | `educational_review_record` (EDUCATIONAL) | `EducationalReview.reviewer` | personal only | **yes** |
| `activate` | `learnlm_activate_rw` | `activate_version` (ACTIVATION) | `VersionActivation.activated_by` | personal only | **yes** (approver) |
| `promote` | `learnlm_promote_rw` | `question_promote`, `question_demote` (PROMOTION/DEMOTION) | `QuestionApproval.promoted_by`, `RemediationAction.applied_by` | personal or legacy | **yes** (approver) |
| `status` | `learnlm_status_rw` | `question_status` (STATUS) | `RemediationAction.applied_by` | personal or legacy | **yes** (publication, approver) |
| `preimage` | `learnlm_preimage_rw` | `preimage_capture` (WRITE) | `QuestionPreImage.captured_by`, batch `created_by`/`frozen_by` | personal or legacy | no (legacy remediation; Agent D's cutover plan decides) |
| `remediate` | `learnlm_remediate_rw` | `remediate_statement`, `reseed_statement`, rollback | `RemediationAction.applied_by` | personal or legacy | no |
| `hiddentest` | `learnlm_hidden_test_rw` | `remediate_hidden_tests`, `remediate_inputs`, `expand_hidden_tests`, `input_repair_pilot`, `rotate_suite`, rollback | `RemediationAction.applied_by` | personal or legacy | no |
| `contract` | `learnlm_contract_rw` | `remediate_contract`, `reseed_contract`, `migrate_contract_v2`, rollback | `RemediationAction.applied_by` | personal or legacy | no |
| `boilerplate` | `learnlm_boilerplate_rw` | `remediate_boilerplate`, `declare_signature`, rollback | `RemediationAction.applied_by` | personal or legacy | no |
| `canary` | any (`CANARY_ROLE` optional) | the QP-G95 canary on a **non-production** database only | (local) | refused for `neondb` and any `neon.tech` host | no: never production |

`default` (POSTGRES_*) on an operator machine is the read-only census login (`learnlm_census_ro`). `resolve_operator` reads `groups_user` through it ([CODE] `_question_trust.resolve_operator` has no `.using(alias)`). It is shared among operators and is never an identity: `verify()` checks the alias connection, and `shared_roles()` refuses the `default` USER.

**Personal mode compared with legacy mode** (`build_operator_alias`): personal mode is selected by `<ALIAS>_ROLE`, which must equal the alias's service role. It requires a password and a host, refuses a `-pooler` host, refuses `learnlm_*`/`postgres`/`neondb_owner`/the `default` login as USER, and defaults `sslmode=require`. Legacy mode is the shared service-role login, byte-identical to before QP-G95. It is offered for the nine older aliases only, and it works only while enforcement is off and while the role is still `LOGIN` (until identity_07).

### 2.1 Environment variables on an operator machine (names only)

The operator machine needs:
- its existing `default` configuration (`POSTGRES_DB/USER/PASSWORD/HOST/PORT` = the census login);
- `SECRET_KEY`, as today;
- per alias it actually uses: `<ALIAS>_USER`, `<ALIAS>_PASSWORD`, `<ALIAS>_HOST` (the direct endpoint), `<ALIAS>_PORT` (5432), `<ALIAS>_DB` (`neondb`), `<ALIAS>_ROLE` (the service role) and `<ALIAS>_SSLMODE` (`require` minimum; see §4.4).
- The author's machine additionally carries the Judge0 configuration for `certify` and `oracle` (Agent A's plan; never printed).

Set **only** the aliases the person runs. One login is never configured for two aliases (settings refuse it). Never set `CANARY_*` on a production-pointing machine.

**Where the password lives (finding C-04).** `<ALIAS>_PASSWORD` must be in the process environment, because the builder ignores `.pgpass` and `PGPASSWORD`. Set it in the shell session, or in an env file **outside** any cloud-synced folder. This repository lives under OneDrive, so a `.env` inside it is uploaded to the cloud. Never commit it, and never put it on Render.

### 2.2 The minimum roster for the first production certification

The code's rules ([CODE] `authoring_evidence.py` 613–859) are:
- the technical reviewer, the educational reviewer and the approver must be **three different staff accounts**;
- the author (`created_by`, `recorded_by`) is in no separation rule, and `reference_review approve` has no author ≠ approver rule.

Owner policy (QP-G94) requires three distinct people per canonical question.

| Person | Functions | Logins (one per alias) |
|---|---|---|
| **A, author** | version, reference authoring, Oracle, quality gate, language certification, ledger decisions | `op_a_version`, `op_a_oracle`, `op_a_certify` |
| **B, technical reviewer** | `question_review_record`; reference review, as in the canary (`reference_review submit/approve/activate`, oracle alias) | `op_b_approve` (+ `op_b_oracle` if B reviews references) |
| **C, educational reviewer** | `educational_review_record` | `op_c_educate` |
| **D, approver** | `question_approve`, `activate_version`, `question_promote`, `question_status` | `op_d_approve`, `op_d_activate`, `op_d_promote`, `op_d_status` |

**Recommended: four people, 9–10 logins.** This mirrors the canary's four accounts. **Code minimum: three people.** The author may also be one of B, C or D by code, but then that person reviews or approves their own work. That is an owner judgement, not a code refusal. B and D both use `learnlm_approve_rw`, through **different** logins mapped to **different** staff accounts.

---

## 3. C-01 and decision D-C1: option A implemented (lead decision; PENDING OWNER REVIEW)

**Implemented (QP-G96, TESTED LOCALLY, not deployed):** migration `0069_qpg96_operator_identity_multi_login` (depends on 0068):
- It drops `operator_identity_one_active_login_per_user` from the model and the database.
- `db_role` stays unique for all time.
- New trigger `groups_operatoridentity_append_only_trg`: it refuses DELETE, re-pointing (`user_id`), renaming (`db_role`), re-dating (`created_at`), re-activation or re-dating of a revocation, and rewriting the note. Only the one-time revocation and extending the note are allowed. This makes the documented "never re-pointed" rule a database rule; it is a compensating control, flagged here for the lead's review.
- Its reverse is refused while any account holds more than one active login (`refuse_reversal_while_an_account_has_several_logins`, listed last so it runs first on reversal).
- Model Meta and docstring updated; OPERATOR_IDENTITY.md §3, §4.3, §4.4, §4.7 and a new §8.

Tests: `groups/test_qpg96_operator_multi_login.py` (9 tests), see §8. Unchanged: owner-only writes, the deny-lists, the SECURITY DEFINER lookups, the 0062/0065/0068 actor triggers, and the three-person rule on staff accounts.

The analysis that led to the decision is kept below.


**The conflict.** `OperatorIdentity` has `UniqueConstraint(user) WHERE revoked_at IS NULL` (`operator_identity_one_active_login_per_user`, models.py:3433, 0062). `build_operator_aliases` refuses one personal login on two aliases. `OPERATOR_IDENTITY.md` §4.3's own example maps `op_alice_approve/_activate/_promote/_status` to one account `alice`. That cannot be loaded.

**TESTED LOCALLY:** `identity_03` for a second login of the same staff account fails with `duplicate key value violates unique constraint "operator_identity_one_active_login_per_user"`. No test pins the constraint. `verify()` and the trigger look up `session_user → user_id` and do not need it.

| Option | What | Cost and risk |
|---|---|---|
| **A (recommended)** | A reviewed migration (e.g. 0069) drops the partial unique constraint. `db_role` stays unique for all time, and a mapping is still never re-pointed. Optional replacement: a unique constraint on (user, service role) is not expressible (the role is not stored), so rely on identity_05 §2–3. | A code and migration change: lead plus owner authorization, tests (the mapping of N logins to one account and `verify()` per login), and a doc fix to OPERATOR_IDENTITY.md §4.3/4.4. No effect while enforcement is off. |
| B | One staff account per function per person (e.g. `alice-approve`, `alice-activate`, …), each with an **unusable** web password. | No code change. However, one human then holds several staff accounts. The three-person rule compares accounts, so it rests on the owner's bookkeeping that no human holds two `approve` accounts, and every additional `is_staff` account is a Django-admin principal. |
| C | Keep enforcement OFF for the first certification. Run in personal mode, and decide A or B before identity_06. | Headers say "NOT VERIFIED (enforcement off)". The trigger does not bind actors. Logins are still personal, and `pg_stat_activity` and the Neon logs show who connected. |

Decision: **A** (lead). Owner review of 0069 is pending. Option C (enforcement OFF for the first certification) remains available independently; it is the current state.

---

## 4. Neon direct-endpoint verification (task 4): owner-run, NOT RUN

### 4.1 Find the direct host

- In the Neon console, open the project, then **Connect**, and select the branch, the database `neondb` and the role. Turn **Connection pooling OFF**. The host shown is the direct one.
- Alternatively, remove `-pooler` from the pooled host. Neon documents that the pooled hostname is the direct one with `-pooler` added to the endpoint ID (`ep-…-123456-pooler.<region>.aws.neon.tech` becomes `ep-…-123456.<region>.aws.neon.tech`).
- The settings builder refuses any host containing `-pooler` in personal mode. The `-pooler` check is a host-name heuristic (OPERATOR_IDENTITY.md §7.6).

### 4.2 Test `-c role=` there (branch first; then production)

Run this after identity_01, the grants, and identity_02 for one login, from the person's machine (libpq ≥ 14 for SNI; the project's psycopg binary bundles libpq 18.0.3, [TESTED LOCALLY: `psycopg.pq.version()` = 180003]).

```
# psql (password prompted; PGOPTIONS is libpq's env form of the options parameter)
PGOPTIONS="-c role=learnlm_approve_rw" psql "host=<direct host> port=5432 dbname=neondb user=op_<person>_approve sslmode=require" -X -c "SELECT session_user, current_user, current_setting('role'), (SELECT usename FROM pg_stat_activity WHERE pid = pg_backend_pid()) AS authenticated"
# PowerShell: $env:PGOPTIONS = '-c role=learnlm_approve_rw'; psql "...same..." -X -c "...same..."; Remove-Item Env:PGOPTIONS
```

Expected: `op_<person>_approve | learnlm_approve_rw | learnlm_approve_rw | op_<person>_approve`. Then, without `PGOPTIONS`, `SELECT count(*) FROM groups_question` must fail with "permission denied" (NOINHERIT).

Then the Django path, with that person's `APPROVE_*` set (personal mode):

```
cd backend/LearnLM
python scripts/qpg96_identity_check.py --alias approve
```

It prints PASS/FAIL per check and no secret. "mapped staff account" is FAIL until identity_03. Exit 0 means every check passed.

### 4.3 If Neon does not honour `-c role=`

There are three outcomes:
- **(a)** The expected row appears. Proceed.
- **(b) Silently dropped:** `current_user` = the person, and the script reports "service role applied: FAIL".
- **(c) Rejected:** the connection fails and names the option or parameter.

| Fallback | How | Security property | Code change? | Evidence |
|---|---|---|---|---|
| **F2: server-side default** | `ALTER ROLE op_x IN DATABASE neondb SET role = 'learnlm_<x>_rw'` (commented block in identity_02). The server applies it at session start, independently of the startup packet. | Unchanged. `session_user` = person. The default applies only through the person's single membership (SET TRUE, INHERIT FALSE). `RESET ROLE` returns to the person, who holds nothing. | **None** for (b): the builder still sends `-c role`, which is dropped, and the default applies. For (c) the builder must stop sending the option, so this is a code change. | TESTED LOCALLY (`test_f2_…`, PG 17.11 + 15.4) |
| **F1: SET ROLE after connect** | Django 5.2 `OPTIONS['assume_role']`: `DatabaseWrapper._configure_role` runs `SET ROLE` right after connecting, before any query. | **Preserved.** `SET ROLE` never changes `session_user`, and `pg_stat_activity.usename` stays the person. `verify()` and the 0062 trigger therefore bind the same login. Before the SET, the session holds nothing (NOINHERIT). After `RESET ROLE`, it again holds nothing. It cannot SET ROLE to any role it is not a member of. **Requires the direct endpoint:** in transaction pooling a session-level SET is lost or leaked between clients. | **Yes**, reviewed: `common/operator_aliases.py` personal mode emits `{'assume_role': role}` instead of `{'options': '-c role=…'}`, plus the matching `test_qpg95_operator_aliases` expectations and OPERATOR_IDENTITY.md §7.3. Not done here. | TESTED LOCALLY (`test_f1_…`: the trigger refuses a forged actor through an `assume_role` connection; RESET ROLE gives "permission denied") |

`qpg96_identity_check.py` reports which mechanism the alias asks for, and judges only the outcome (`current_user` must equal the service role, and the person must hold nothing).

Neon's old-client SNI workaround also uses `options` (`options=endpoint=<id>`). With libpq ≥ 14 it is not needed. Do not combine it with `-c role` unless the branch shows that it is required.

### 4.4 sslmode

- Neon requires TLS. Personal mode defaults to `sslmode=require` (encrypted, server certificate not verified).
- Recommended: `<ALIAS>_SSLMODE=verify-full` with `PGSSLROOTCERT=system` (libpq ≥ 16 uses the OS trust store) and optionally `PGCHANNELBINDING=require`. These protect the SCRAM exchange against a man-in-the-middle. [ASSUMPTION: rehearse on the branch. Not tested locally, because the local server has no TLS.]
- The script fails "TLS" when the database is `neondb` and the session is not encrypted.
- `disable`, `allow` and `prefer` are for local rehearsal only.

### 4.5 Other Neon unknowns to check on the branch

| Id | Unknown | How to check |
|---|---|---|
| N-1 | Neon accepts `CREATE ROLE … LOGIN NOINHERIT` by `neondb_owner` | identity_02 result row: `rolinherit = f` |
| N-2 | `\password` (a pre-hashed SCRAM verifier) is accepted for an SQL-created role. Neon may impose its own password rules on SQL-set passwords. | The owner runs `\password`, and the person's first connection succeeds |
| N-3 | `neondb_owner` holds **ADMIN OPTION** on the pre-existing `learnlm_*` roles. Needed on PG 16+ to `GRANT <service> TO <person>`. | identity_00 §1 `owner_has_admin`. identity_02 refuses with "plan risk N-3". TESTED LOCALLY: the refusal fires. If it is false, the role's creator (or Neon support) must grant, or the role must be recreated by `neondb_owner`. That is an owner decision. |
| N-4 | `GRANT … WITH INHERIT FALSE, SET TRUE` accepted (PG 16+ syntax) | identity_02 membership row `f / t / f` |

---

## 5. The person-side check: `scripts/qpg96_identity_check.py`

- **Read-only.** One transaction declared READ ONLY, STABLE lookups only, and no session SET.
- **`--alias` is required.** `default` and `canary` are refused, as is every name outside the thirteen operator aliases and `census` and an alias not configured in this environment (exit 2; nothing connected; `default` is never opened).
- **It reports:**
  - server version and database;
  - `session_user`, `current_user`, `pg_stat_activity.usename`;
  - whether the service role was applied, and through which configured mechanism;
  - the person's attributes;
  - memberships (exactly one; on PG 16+, INHERIT FALSE / SET TRUE / no ADMIN);
  - that the person alone holds no table privilege and no EXECUTE on the activation lock function;
  - that the service role is NOLOGIN;
  - the mapped staff id, through the SECURITY DEFINER lookup (`--expect-user-id N` compares it);
  - whether enforcement is on (the policy row, plus whether the env flag is set);
  - whether the host is `-pooler`, and TLS.
- **It never prints** a password, host, DSN or `.env` value. On an exception it prints the type only.
- **Exit codes:** 0 all PASS, 1 any FAIL, 2 refused, 3 error.
- **Run it** after identity_02 (mapping FAIL expected), after identity_03/04 (all PASS), and after identity_06 (enforced=True).

---

## 6. Ordered activation procedure (task 5)

Run every step on the **Neon branch first** (Agent B's `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`), then on production, always through the **direct** endpoint. On a branch the database is also named `neondb`, so production gates treat it as production. Every row is **OWNER APPROVAL REQUIRED** and **NOT RUN**.

| # | Step | Who / where | File or command | Stop if |
|---|---|---|---|---|
| 0 | Decisions: roster (§2.2), review of 0069 (§3), sslmode (§4.4). 0069 deployed with the release (`migrate`), on the branch first. | owner | n/a | identity_00 §8b is not `t, f` |
| 1 | Inspect (read-only) | owner, neondb_owner | `identity_00_inspect_readonly.sql` | identity mechanism absent; unexpected LOGIN roles; `owner_has_admin = f` on a role a person will join (N-3) |
| 2 | Service roles NOLOGIN, then grants, then census revokes, then grant validation | owner | `identity_01_service_roles.sql` (a no-op if Agent B's `10_roles_and_grants.sql` already created them), then B's `10_…`, `20_…`, `30_…` | any validation row unexpected |
| 3 | Person logins, one run per login | owner | `identity_02_person_logins.sql -v login=op_<p>_<alias>`, then `\password op_<p>_<alias>` (one-time, 24 h) | any REFUSED |
| 4 | Person sets their own password | each person, connected **without** a role option | `\password op_<p>_<alias>` | n/a |
| 5 | Remove expiry | owner, after the person confirms | `identity_02b_confirm_password_changed.sql` | n/a |
| 6 | Operator machine settings (personal mode), **never Render** | each person | `<ALIAS>_USER/PASSWORD/HOST/PORT/DB/ROLE/SSLMODE` (§2.1). `SPARKLM_OPERATOR_IDENTITY` stays unset. | settings refuse to load (fix the named variable) |
| 7 | Verify each alias on the direct endpoint | each person | §4.2 psql, then `python scripts/qpg96_identity_check.py --alias <a>`. Only "mapped staff account" may FAIL. Also each command's dry-run or preview through the alias (PRODUCTION_ROLES_AND_GRANTS §6.5). | "service role applied" FAIL, then go to §4.3 |
| 8 | Mapping rows | owner | `identity_03_mapping_rows.sql -v login=… -v username=… -v note=…`. With 0069 applied: one row per login, several per account allowed. Without 0069: at most one per account (the file says so). | any REFUSED |
| 9 | Policy row explicitly OFF | owner | `identity_04_policy_initial_off.sql` | `enforced = t` already (investigate) |
| 10 | Owner-side verify, then person-side verify | owner, persons | `identity_05_verify_owner_side.sql` (every "expect zero rows" section is zero; fill in §8 for the chain = 3 accounts), then the script per alias with `--expect-user-id` = all PASS | any row or FAIL |
| 11 | **Keep `SPARKLM_OPERATOR_IDENTITY` OFF.** The first certification may run here in personal mode with enforcement OFF (D-C1 option C). | owner | n/a | n/a |
| 12 | Branch only: per-command enforcement rehearsal | each person, on the **branch** | `SPARKLM_OPERATOR_IDENTITY=enforce` for one command (the environment can only turn enforcement on). Each person runs their commands once. Then check refusals: another person's `--operator`, and an unmapped login. | any unexpected acceptance |
| 13 | **Owner switch-on decision** | owner | n/a | 0069 not applied (identity_06 refuses) |
| 14 | Enforce | owner | `identity_06_switch_on.sql -v expected_logins=N -v note=…` (refuses with an unmapped login, a count mismatch or an unsafe mapping) | any REFUSED |
| 15 | Post-switch verification | owner, persons | Script per alias (enforced=True). One real command per person. One negative check (a mismatched `--operator` is refused; nothing is written). Web app smoke check (`/healthz`, a learner submission). | any failure: §7 R1 |
| 16 | Retire shared logins (separate decision) | owner | `identity_07_retire_shared_logins.sql` | n/a |

Things that go on **operator machines only**: every `<ALIAS>_*` variable, `SPARKLM_OPERATOR_IDENTITY=enforce` (rehearsal only), the personal passwords, and the script. **Never on Render**: QP-G95 GR-185 and GR-196, and preflight item 5 (`SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md`). Render keeps `SPARKLM_OPERATOR_IDENTITY` unset; enforcement is decided by the database policy row, not by Render.

## 7. Rollback (`identity_90_rollback.sql`): OWNER APPROVAL REQUIRED, NOT RUN

| Level | Effect | When |
|---|---|---|
| R1 | `enforced = false` (one UPDATE; effective at the next command) | Anything goes wrong after step 14 |
| R2 | Revoke one login: mapping `revoked_at`, `NOLOGIN`, membership REVOKEd, open sessions listed | A person leaves, or a credential is suspected |
| R3 | DROP a login that was **never** mapped (refused otherwise) | A login created by mistake |
| R4 | Restore one legacy shared login (`LOGIN`), refused while enforced, nine legacy roles only | Emergency return to legacy mode after R1 |

Never DELETE or re-point a mapping row. Never migrate 0062 backwards. Never disable a trigger.

## 8. Local evidence (TESTED LOCALLY; not Neon, not production)

- **SQL rehearsal** on PG **17.11** exact (`learnlm_pg1711_g91`, :5434, database `test_test_learnlm_g96_c`), Linux psql 17.11, with the CRLF files fed byte-for-byte. All of it ran inside one transaction that was **rolled back**, as a non-superuser `CREATEROLE` role standing in for `neondb_owner`.
  - The happy path ran 00 → 01 (×2) → 02 (×2) → 02b → 03 (×2) → 04 (×2) → 05 → 06 → R1 → R2 → 05 → 02 → R3 → 07 → R4. It exited 0 with no error.
  - Six negative runs each exited 3 with the named refusal: owner without ADMIN (N-3); a second login for one account (C-01, unique violation); re-point; bad name; switch-on with an unmapped login; R4 while enforced.
  - Afterwards, no residue: 0 test roles, users or mapping/policy rows.
- **Script tests** (`groups/test_qpg96_identity_check.py`):
  - PG 17.11: **28 passed**;
  - PG 15.4: **27 passed, 1 skipped** (the PG 16+ grant form);
  - with the writer guard, QP-G95 aliases, QP-G94 identity-production and feature-flag tests: **279 passed** on 17.11.
- **0069 (QP-G96, lead decision A):**
  - RED before the change: `test_qpg96_operator_multi_login.py` 8 failed and 1 passed (the db_role-unique test). The failures were the UniqueViolation `operator_identity_one_active_login_per_user`, UPDATE/DELETE not refused, the constraint still in the model and the database, and 0069 missing.
  - GREEN: see the C report and the results table in the lead's evidence index.
  - SQL re-rehearsal with 0069 applied (17.11, rolled back): the happy path, with bob holding two mapped logins and switch-on with 4 logins, exited 0. A second login for one account is mapped. An owner `UPDATE … SET user_id` is refused ("never re-pointed"), and an owner `DELETE` is refused ("append-only"). The other negatives are unchanged.
- **Observation:** during the session, `learnlm_version/certify/educate/activate_rw` appeared (NOLOGIN) in the shared local 17.11 cluster, created by another agent's rehearsal. Pre-existing roles without owner ADMIN are exactly the N-3 case.

## 9. Findings

The lead assigns GR numbers.

| Id | Severity | Finding | Proposed handling |
|---|---|---|---|
| C-01 | Major → **fixed locally (0069), pending owner review** | One active login per staff account (0062) contradicted one login per function (GR-156 builder; OPERATOR_IDENTITY.md §4.3). Confirmed by local rehearsal. | Option A, lead decision: migration 0069 plus an append-only trigger on the mapping (§3) |
| C-02 | Medium | `neondb_owner` may lack ADMIN OPTION on pre-existing service roles (PG 16+), so `GRANT <service> TO <person>` fails | identity_00 §1 shows it; identity_02 refuses clearly; owner remedy on the branch |
| C-03 | Medium | Neon's handling of `-c role=` on the direct endpoint is unknown | §4.2 test; F2 (no code) or F1 (reviewed code) |
| C-04 | Medium | Personal passwords must be in the process environment; the repository is in a OneDrive-synced folder | Session-only, or an env file outside synced folders (§2.1) |
| C-05 | Low | The technical reviewer reviews references through the `oracle` alias, so needs a second login. `reference_review approve` has no author ≠ approver rule. | Roster §2.2; a later code rule, if the owner wants one |
| C-06 | Low | OPERATOR_IDENTITY.md §4.3/§4.4 examples: plain `GRANT` (no INHERIT FALSE), no superuser exclusion on the mapping insert | §4.3/§4.4 now point to the stricter identity_*.sql (QP-G96) |
| C-08 | Info | Agent B's `scripts/qpg96_neon_verify.py` pins `LEAF = 0068_qpg94_judge0_ledger` and the post-0068 trigger set. With 0069 the leaf is 0069 and there is one more trigger (`groups_operatoridentity_append_only_trg`). | Agent B or the lead updates the pins |
| C-07 | Info | "The web app is unaffected by switch-on" rests on a grep (no view or admin writer of a guarded table with a non-NULL actor) | Re-check on the branch at step 15 |
