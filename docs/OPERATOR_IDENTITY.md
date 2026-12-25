# Operator identity (GR-106, QP-G90)

**Status:** implemented and tested on local PostgreSQL. **Not active in production.** Enforcement is **OFF**.
Activating it needs per-person database roles, a settings change and explicit owner authorization.
GR-106 is therefore *partially resolved*: the mechanism exists, but production still trusts `--operator`.
QP-G94 (GR-134): the production arrangement (person logins with `NOINHERIT` and `-c role=<service role>`) is now proved on local PG 15 and on the exact production version 17.11 (§4.1). Neon's pooler is still unverified (§4.2).
QP-G95 (GR-156): the per-person alias settings are implemented (§7): thirteen operator aliases, personal mode with `<ALIAS>_ROLE`, the pooled endpoint refused, and fail-closed validation. Nothing is configured or enabled in production.
QP-G96 (finding C-01, lead decision option A, **pending owner review**): migration `0069_qpg96_operator_identity_multi_login` lets one staff account hold **several active logins, one per function**, and makes the mapping append-only in the database (§8). The production procedure and SQL are in `docs/release/SPARKLM_QPG96_OPERATOR_IDENTITY_PRODUCTION_PLAN.md` and `docs/release/qpg96_sql/identity_*.sql`.

## 1. The problem

Every operator command takes `--operator USERNAME`. Before QP-G90, `resolve_operator` checked only that the account exists, is active and is staff. Anyone holding a service role's password could therefore record a review as one staff account and approve it as another. The four-eyes rule proved two different *recorded accounts*, not two *people*.

## 2. What the database can and cannot prove

Operator commands write through per-function aliases (`preimage`, `remediate`, `hiddentest`, `oracle`, approval, promotion, status, …). In production each alias logs in as a **shared service role** (`learnlm_approve_rw`, …).

- **`current_user`** names a privilege set, never a person.
- **`session_user`** is the role that *authenticated* the connection. Observed on PostgreSQL 15 and 17.11 (QP-G90):
  - `SET ROLE` changes `current_user` but never `session_user`.
  - A non-superuser cannot run `SET SESSION AUTHORIZATION`.
  - A **superuser can**. `session_user` then reports the assumed role, but `pg_stat_activity.usename` still shows the login that authenticated. The mismatch is detected and refused.
- **A login identifies a human only if exactly one human holds its credentials.** The database cannot see this. It is an operational rule that the owner must uphold. Shared service roles, the web application's role (`default` alias), `postgres`/`neondb_owner` and superusers are always refused.

## 3. Mechanism (migration `0062_operator_identity`)

| Piece | What it does |
|---|---|
| `groups_operatoridentity` | Maps a personal login (`db_role`) to a staff account. `db_role` is unique for all time. Since 0069 (QP-G96) an account may hold several active logins, one per function (before 0069: at most one). A row is revoked by setting `revoked_at`; it is never re-pointed. Since 0069 the database enforces this: DELETE, re-pointing, renaming and re-activation are refused, and only the one-time revocation and extending the note are allowed. |
| `groups_operatoridentitypolicy` | One owner-written row (`id = 1`). `enforced = true` turns enforcement on. |
| `groups_operator_identity_enforced()` / `groups_operator_identity_session_user_id()` | SECURITY DEFINER lookups. Operator roles need **no** privilege on the mapping, the policy or the user table (production grants on the user table read only `id`). |
| Trigger `…_identity_trg` on the evidence tables | **Server-side enforcement:** while enforced, refuses any row whose actor is not the staff account mapped to the authenticated login (see the table below). Editing the Python client cannot bypass it. |
| `groups/operator_identity.py` `verify()` | The same check, made early in every operator command, with a clear message. It runs at the two choke points: `_question_trust.resolve_operator(username, alias)` and `_preimage_ops.run_gates`. |
| Deny-lists (`OPERATOR_IDENTITY_FORBIDDEN`) | Every technical role's production gate refuses a role that could INSERT, UPDATE, DELETE or TRUNCATE the mapping or the policy. |

The trigger guards these actors:

| Table | Actor column | When |
|---|---|---|
| QuestionReview | `reviewer` | insert |
| QuestionApproval | `approved_by` | insert |
| QuestionApproval | `promoted_by` | when set |
| EducationalReview | `reviewer` | insert |
| QualityRun | `recorded_by` | insert |
| RemediationAction | `applied_by` | insert |
| RemediationBatch | `created_by` | insert |
| RemediationBatch | `frozen_by` | when set |
| ReferenceSolution | `approved_by` | insert, or when set |
| QuestionVersion | `created_by` | insert (review D-08) |
| QuestionPreImage | `captured_by` | insert (review D-08) |
| LanguageCertification | `recorded_by` | insert (migration 0065) |
| VersionActivation | `activated_by` | insert (migration 0065) |

A trigger whose column is missing from the row raises an error instead of letting the row through, whether or not enforcement is on (review D-07).

**Who can switch enforcement:** only the owner, through the policy row. `SPARKLM_OPERATOR_IDENTITY=enforce` can turn it **on** for one command, never off. If the database cannot answer, the code assumes enforcement is on (fail closed).

**Refusals while enforced:**
- the command named no connection;
- the login cannot be read;
- the session is impersonated;
- the login is a superuser;
- the login is shared;
- the login is unmapped or revoked;
- the login is mapped to another staff account.

The existing reviewer ≠ approver rule is unchanged, and now holds between two **logins**.

## 4. Production plan (GR-134, QP-G94) — NOT authorized, owner action

Enforcement stays **OFF** until the owner runs step 7 below. Everything in this section was rehearsed on local PostgreSQL 15 and on the exact production version **17.11** with real non-superuser roles (`groups/test_qpg94_identity_production.py`, 6 tests, and `groups/test_qpg94_grants_canonical.py`). Nothing was run on Neon.

### 4.1 What was proved locally [TEST]

On PG 15 and 17.11, with a person login created `NOINHERIT`, holding no privilege of its own, and a member of exactly one `NOLOGIN` service role built from the `_preimage_ops` grant list:

- Connecting with the startup option `-c role=<service role>` gives `session_user = <person>` and `current_user = <service role>` from the first statement. `pg_stat_activity.usename` is the person (no impersonation is reported).
- Without the option, the person can read nothing (NOINHERIT): the service role's privileges are reachable only by `SET ROLE`.
- A login cannot `SET ROLE` to a service role it is not a member of ("permission denied to set role").
- `verify()` accepts the mapped person. It refuses: an unmapped login, a revoked mapping, a mismatched `--operator` (the login belongs to another staff account), and a login known to be shared.
- With the owner's policy row enforced, the 0062 trigger refuses a forged actor written through exactly this connection, even when the Python check is bypassed. It also refuses an unmapped or revoked login.
- No production role, and no person login, holds any privilege on `groups_operatoridentity` or `groups_operatoridentitypolicy`. The SECURITY DEFINER lookups still answer for them.

### 4.2 What is NOT verified [ASSUMPTION]

- **Neon's pooled endpoint.** Neon's pooler is PgBouncer in transaction mode. It is not verified that it passes the startup `options` parameter (`-c role=…`), or that `session_user` and `pg_stat_activity.usename` then name the person. **Use Neon's direct (non-pooled) endpoint for every operator alias.** The pooled host has `-pooler` in its name; the direct one does not.
- Whether Neon permits `NOINHERIT` login roles created by `neondb_owner`, and role membership grants by it. Rehearse on a Neon branch (step 6) before production.
- Neon's role-management UI may create roles with different defaults (e.g. `INHERIT`). Create operator logins with SQL, as below, and check `rolinherit = false`.

### 4.3 Exact SQL — per person, per function

Run as the database owner, on the Neon **branch** first. `<person>` is a short lowercase name, for example `op_alice`. A person who performs two functions (for example the technical reviewer who also authors) gets **one login per function**. Each login maps to exactly one staff account: the person's own. Since 0069, several logins may map to the same account. The three-person rule compares **staff accounts**, so a person's several logins still count as one person.

> **QP-G96:** the reviewed, idempotent form of the SQL below is `docs/release/qpg96_sql/identity_02_person_logins.sql`. It derives the service role from the login name, sets no password in SQL (use `\password`), and grants `WITH INHERIT FALSE, SET TRUE` (PG 16+). Prefer it to the sketch below.

```sql
-- 1. The service role exists (docs/PRODUCTION_ROLES_AND_GRANTS.md). It is NOLOGIN.
ALTER ROLE learnlm_approve_rw NOLOGIN;            -- only if it was created LOGIN

-- 2. One login per person per function. The password is set by the person and never shared.
CREATE ROLE op_alice_approve LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD '<set by Alice>';
GRANT CONNECT ON DATABASE neondb TO op_alice_approve;
GRANT learnlm_approve_rw TO op_alice_approve;      -- membership only; NOINHERIT
-- Optional server-side default, [ASSUMPTION: not tested locally; only the
-- startup option `-c role=` of section 4.5 was tested]:
ALTER ROLE op_alice_approve IN DATABASE neondb SET role = 'learnlm_approve_rw';

-- 3. Check it.
SELECT rolname, rolinherit, rolsuper, rolcanlogin FROM pg_roles
WHERE rolname = 'op_alice_approve';                 -- expect f, f, t
```

The functions, and the service role each person login joins:

| Function | Service role | Person (example) |
|---|---|---|
| author: version, certify, Oracle, quality gate | `learnlm_version_rw`, `learnlm_certify_rw`, `learnlm_oracle_rw` | `op_bob_version`, `op_bob_certify`, `op_bob_oracle` |
| technical reviewer | `learnlm_approve_rw` | `op_carol_review` |
| educational reviewer | `learnlm_educate_rw` | `op_dana_educate` |
| approver | `learnlm_approve_rw`, `learnlm_activate_rw`, `learnlm_promote_rw`, `learnlm_status_rw` | `op_alice_approve`, `op_alice_activate`, `op_alice_promote`, `op_alice_status` |

The technical reviewer and the approver use the same service role (`learnlm_approve_rw`), through **different person logins**. Four-eyes and the three-person rule are enforced on the recorded accounts, and, once identity is enforced, on the logins.

### 4.4 Mapping rows (owner only)

```sql
INSERT INTO groups_operatoridentity (db_role, user_id, created_at, note)
VALUES ('op_alice_approve', (SELECT id FROM groups_user WHERE username = 'alice'
                             AND is_staff AND is_active), now(), 'GR-134 ticket …');
```

One row per person login. `db_role` is unique for all time. Since 0069 (QP-G96) a staff account may have several **active** logins, one per function. Before 0069 the constraint `operator_identity_one_active_login_per_user` allowed only one. The reviewed form, which looks up the staff id and refuses superuser accounts and re-pointing, is `docs/release/qpg96_sql/identity_03_mapping_rows.sql`. Check after inserting:

```sql
SELECT i.db_role, u.username, i.revoked_at FROM groups_operatoridentity i
JOIN groups_user u ON u.id = i.user_id ORDER BY 1;
```

### 4.5 Django alias settings (QP-G95: implemented, see §7)

> **QP-G95 (2026-12-18):** this change is now made, in `common/operator_aliases.py` (called from `settings.py`), with stricter rules than the sketch below. §7 is authoritative. The text below is kept as the QP-G94 proposal.

Each operator alias connects as the person and assumes the service role at startup. Before QP-G95, `settings.py` defined `oracle`, `approve`, `promote`, `status` (and the repair aliases) with `OPTIONS: {}`, and has **no** aliases for `version`, `certify`, `educate` or `activate`. Proposed change, per alias (example for `approve`):

```python
if os.getenv("APPROVE_USER"):
    DATABASES['approve'] = {
        ...,                                   # unchanged
        'HOST': os.getenv('APPROVE_HOST', ''), # the DIRECT (non -pooler) endpoint
        'USER': os.getenv('APPROVE_USER'),     # the PERSON login, e.g. op_alice_approve
        'OPTIONS': ({'options': f"-c role={os.getenv('APPROVE_ROLE')}"}
                    if os.getenv('APPROVE_ROLE') else {}),
    }
```

…plus the same four new aliases (`VERSION_*`, `CERTIFY_*`, `EDUCATE_*`, `ACTIVATE_*`). The allow-list gate checks `current_user`, which is then the service role, so it passes unchanged. `verify()` checks `session_user`, which is the person.

### 4.6 Switch-on order

1. **Inspect (read-only).** List login roles and who holds each password: `SELECT rolname, rolcanlogin, rolinherit, rolsuper FROM pg_roles ORDER BY 1;`. Confirm that no service role is `LOGIN` with a shared password still in use.
2. **Branch.** Create a Neon branch. Do every following step there first.
3. **Roles and grants** (`docs/PRODUCTION_ROLES_AND_GRANTS.md`), then person logins (§4.3).
4. **Settings change** (§4.5), reviewed and deployed with enforcement still off. Each operator runs `SELECT session_user, current_user` through their alias, and the answer must be (person, service role).
5. **Mapping rows** (§4.4).
6. **Rehearse** on the branch with enforcement on **for one command at a time**: `SPARKLM_OPERATOR_IDENTITY=enforce` (it can switch enforcement on for one command, never off). Each person runs their commands once. Check the refusals: another person's `--operator` is refused, and an unmapped login is refused.
7. **Enforce** on production (owner):
   ```sql
   INSERT INTO groups_operatoridentitypolicy (id, enforced, changed_at, note)
   VALUES (1, true, now(), 'GR-134 activation')
   ON CONFLICT (id) DO UPDATE SET enforced = true, changed_at = now(), note = EXCLUDED.note;
   ```
8. **Retire shared passwords.** `ALTER ROLE learnlm_approve_rw NOLOGIN;` (and every other service role), so that no one can connect as a shared role.

### 4.7 Rollback

- **Enforcement off** (owner, one statement, takes effect at the next command):
  `UPDATE groups_operatoridentitypolicy SET enforced = false, changed_at = now(), note = 'rollback: …' WHERE id = 1;`
  Evidence recorded while enforced stays valid. Nothing is rewritten.
- **One person.** `UPDATE groups_operatoridentity SET revoked_at = now() WHERE db_role = 'op_x';` then `ALTER ROLE op_x NOLOGIN;`. Never DELETE a mapping row; the 0062 reverse guard refuses to drop the mechanism while rows exist. Since 0069 the database refuses the DELETE itself, and refuses clearing `revoked_at` again. The reverse of 0069 is refused while any account holds several active logins.
- **Settings.** Reverting §4.5 to the shared login works only while enforcement is off, because a shared login is always refused while enforced.
- Do **not** migrate backwards. Do not disable the trigger.

## 5. Limits (stated, not solved)

- A superuser or a table owner can disable triggers (GR-113). Neon's `neondb_owner` is such a role. Its use must be restricted to schema changes.
- Shared credentials defeat any login-based identity.
- Commands run on operators' machines. The Python check can be edited away; the database trigger cannot, without owner rights.
- Enforcement covers the actor columns in the table above, not every operator write (e.g. an Oracle execution records its operator only inside the free-form `executor` JSON, which `question_approve` copies into `QuestionApproval.executed_by` as an attribution label; that JSON is not checked by the trigger — QP-G90 review D-08, recorded in the register).

## 6. Tests

`groups/test_qpg94_identity_production.py` (QP-G94, 6 tests, PG 15 + 17.11) proves the production arrangement of §4.1 with NOINHERIT person logins and `-c role=`.

`groups/test_qpg90_operator_identity.py` (20 tests) uses real PostgreSQL login roles and separate connections. It covers:
- mapped login proves itself;
- cross-account refusal;
- unmapped login;
- revoked mapping;
- shared role;
- superuser;
- `SET SESSION AUTHORIZATION` impersonation;
- `SET ROLE` keeps the personal login;
- missing connection;
- unreadable login;
- two operators through the real `question_review_record` / `question_approve` (an impersonation attempt in each direction, plus the four-eyes rule);
- deny-list structure;
- privilege gate;
- the database policy cannot be switched off from the environment;
- the trigger refuses a forged actor and an unmapped login;
- unchanged behaviour without enforcement;
- the 0062 reverse guard.

## 7. Per-person operator aliases (GR-156, QP-G95, 2026-12-18)

**Status:** implemented and tested locally (PG 15 and exact 17.11). **Not configured anywhere and not enabled in production.** Identity enforcement stays **OFF**. Setting the variables below on an operator's machine is an owner step, done on a Neon branch first (§4.6 step 4).

### 7.1 Where

`backend/LearnLM/common/operator_aliases.py` builds every operator alias from a plain environment mapping. `settings.py` calls `build_operator_aliases(os.environ, default_user=<the default alias's USER>)` and adds the result to `DATABASES`. The module is pure (no connection, no Django setup), so every rule is unit-tested from dicts. The `default` alias (the web application) is not built or changed by it.

### 7.2 Aliases and service roles

| Alias | Service role (`<ALIAS>_ROLE` must equal it) | Commands | Legacy shared login allowed? |
|---|---|---|---|
| `remediate` | `learnlm_remediate_rw` | `remediate_statement`, `reseed_statement`, rollback | yes |
| `preimage` | `learnlm_preimage_rw` | `preimage_capture` | yes |
| `hiddentest` | `learnlm_hidden_test_rw` | `remediate_hidden_tests`, `remediate_inputs`, … | yes |
| `contract` | `learnlm_contract_rw` | `remediate_contract`, `reseed_contract`, … | yes |
| `boilerplate` | `learnlm_boilerplate_rw` | `remediate_boilerplate`, `declare_signature` | yes |
| `oracle` | `learnlm_oracle_rw` | `oracle_execute`, `quality_gate --record`, `judge0_ledger`, reference authoring | yes |
| `approve` | `learnlm_approve_rw` | `question_review_record`, `question_approve` | yes |
| `promote` | `learnlm_promote_rw` | `question_promote`, `question_demote` | yes |
| `status` | `learnlm_status_rw` | `question_status` | yes |
| `version` (new) | `learnlm_version_rw` | `version_record_canonical`, `question_versions --apply` | **no** |
| `certify` (new) | `learnlm_certify_rw` | `certify_language --runner judge0 --record`, `judge0_ledger` | **no** |
| `educate` (new) | `learnlm_educate_rw` | `educational_review_record` | **no** |
| `activate` (new) | `learnlm_activate_rw` | `activate_version` | **no** |

**Which aliases need a personal identity.** All thirteen. Each one writes evidence that names a person: `captured_by` and the batch's `created_by` / `frozen_by` (preimage), `applied_by` (the four repair aliases and `status`), `recorded_by` / `approved_by` (oracle), `reviewer` / `approved_by` (approve), `promoted_by` (promote), `created_by` (version), `recorded_by` (certify), `reviewer` (educate) and `activated_by` (activate). So every alias supports personal mode. The nine older aliases keep their legacy shared login as the rollback path of §4.7, which works only while enforcement is off. It also stops working by itself at §4.6 step 8, when the service roles become `NOLOGIN`. The four new aliases never had a shared login (their roles are created `NOLOGIN`), so they accept personal mode only. The `reseed` alias stays undefined.

### 7.3 Environment variables (per alias `<ALIAS>`, e.g. `APPROVE`)

| Variable | Purpose |
|---|---|
| `<ALIAS>_USER` | The login. Empty or unset means **the alias does not exist**, and every other `<ALIAS>_*` variable is ignored. `--alias <alias>` then fails with "connection doesn't exist". Nothing falls back to `default`. In personal mode: the person's own login, one per person per function (§4.3). |
| `<ALIAS>_PASSWORD` | That login's password. **Required in personal mode.** It is never replaced by a shared password, `PGPASSWORD` or `.pgpass`. |
| `<ALIAS>_HOST` | **Required in personal mode:** one host, Neon's **direct** endpoint. A host containing `-pooler` is refused (§4.2: the pooler is not verified to pass `-c role=`). |
| `<ALIAS>_PORT` | Default `5432`. Must be 1–65535. |
| `<ALIAS>_DB` | Default `neondb`. |
| `<ALIAS>_ROLE` | Turns on **personal mode**. It must be exactly the alias's service role (§7.2). It becomes `OPTIONS={'options': '-c role=<role>'}`. |
| `<ALIAS>_SSLMODE` | libpq `sslmode`, one of `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full`. Personal mode defaults to `require`. Legacy mode adds it only when set. |

Safe placeholder example (an operator's own `.env`, never the web service's):

```
APPROVE_USER=op_<person>_approve
APPROVE_PASSWORD=<set by the person, never shared>
APPROVE_HOST=<neon direct endpoint, without -pooler>
APPROVE_DB=neondb
APPROVE_ROLE=learnlm_approve_rw
APPROVE_SSLMODE=require
```

### 7.4 Refusals (settings refuse to load: `OperatorAliasError`, an `ImproperlyConfigured`)

When `<ALIAS>_USER` is set, any of the following stops settings from loading. **All** problems in **all** aliases are listed at once, and the text names variables only, never a value.

- **Personal mode:**
  - `_PASSWORD` or `_HOST` is missing.
  - The host is pooled (`-pooler`), or lists more than one host.
  - `_ROLE` is not a lowercase identifier (`[a-z_][a-z0-9_]{0,62}`), or is not the alias's role. This closes injection through `-c role=`: a space, quote, backslash, newline or a second `-c` cannot reach the server.
  - `_USER` is not a lowercase identifier, or names a service role (`learnlm_*`), or equals the role.
  - The same personal login is configured for two aliases.
- **Any mode:**
  - `_USER` is `postgres`, `neondb_owner` or the web application's own login (the `default` USER).
  - The port is invalid.
  - The sslmode is unknown.
  - The database name contains whitespace.
- **The four new aliases:** `_USER` without `_ROLE`.

**Decision (fail closed at load).** A wrong operator configuration is refused when settings load, not at the first query. This also means a partial operator configuration in the **web service's** environment would stop the web service. So never set any `<ALIAS>_*` variable on Render.

**Redaction.** Each built entry is an `OperatorAliasSettings` (a `dict`), whose `repr`/`str` show `PASSWORD`, `USER`, `HOST` and `NAME` only as `<set>`/`<unset>`.

**Backward compatibility.** Legacy mode (no `_ROLE`) builds exactly the pre-QP-G95 dict (tested). These are deliberate breaks, because each was unsafe:
1. An operator alias can no longer log in as `postgres`, `neondb_owner` or the `default` login.
2. A malformed `_PORT`, `_DB` or `_SSLMODE` is refused instead of failing later.
3. A personal-mode login can no longer use an ambient password.

### 7.5 Tests [TEST]

`groups/test_qpg95_operator_aliases.py`, 146 tests, all passing on PG 15 (15.4) and exact 17.11 (the canary tests of §7.7 included):
- pure construction: complete, absent, partial, invalid or injected role, pooled or multiple host, forbidden logins, duplicate logins, legacy byte-compatibility, no secret in any error, `repr`, `str`, `pprint` or `deepcopy`;
- the real `settings.py` imported in a child process: no operator variable gives no alias; personal aliases are built; the `default` entry is identical; partial or invalid configuration refuses to load without leaking;
- real PostgreSQL: a helper-built alias to the local server gives `(session_user, current_user) = (person, service role)` and `pg_stat_activity.usename = person`; the same person without `_ROLE` is refused `SELECT` ("permission denied"); a role the person does not hold fails at connect.

### 7.6 Not verified [ASSUMPTION]

- Neon's direct endpoint accepting `-c role=` with a NOINHERIT login created by `neondb_owner`: rehearse on a branch (§4.2, §4.6 step 4).
- The `-pooler` check is a host-name heuristic for Neon. Another provider's pooler would not be detected.
- libpq still reads other `PG*` environment variables (e.g. `PGSERVICE`, `PGSSLROOTCERT`) on the operator's machine. Explicit settings win for user, password, host, port, database, options and sslmode.

### 7.7 Canary database (non-production Judge0 canary)

The `canary` alias is an explicit **non-production** connection, built by the same module from `CANARY_USER`, `CANARY_PASSWORD`, `CANARY_HOST`, `CANARY_PORT` (default `5432`), `CANARY_DB`, and optionally `CANARY_ROLE` (any valid role name, becomes `-c role=`) and `CANARY_SSLMODE` (added only when set). `CANARY_USER` unset or empty means no alias.

**It refuses to exist** (settings do not load; the error names variables only) when:
- `CANARY_DB` is missing (there is no default, because the usual default is the production name), or equals `neondb` (any case; pinned to `_preimage_ops.PRODUCTION_DATABASE`);
- `CANARY_HOST` is empty (libpq would take `PGHOST`), lists more than one host, or contains `neon.tech`;
- `CANARY_PASSWORD` is missing, `CANARY_USER` is `neondb_owner`, or the role, port or sslmode is invalid.

**Decision: no Neon host at all.** Production lives on Neon, and a Neon branch's endpoint cannot be told apart from production's by its name. A branch database is also called `neondb` by default. So the canary runs only against a non-Neon server, for example the local Docker PostgreSQL. Using a Neon branch would need a database created there under another name **and** a reviewed code change that pins the branch endpoint. That is not provided.

**Operator lookup reads `default` (lead finding, confirmed [CODE]).** `_question_trust.resolve_operator` finds the staff account with `get_user_model().objects.filter(username=…)`, with no `.using(alias)`, so it reads the **`default`** alias. `default` comes from `POSTGRES_*`. `settings.py` calls `load_dotenv(override=False)`, so variables already set in the shell win over `.env`. The canary shell must therefore also set `POSTGRES_DB`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER` and `POSTGRES_PASSWORD` to the **same** non-production database. Otherwise operator lookup, and anything else on `default`, reads production.

**Preflight.** `common.operator_aliases.assert_non_production(settings.DATABASES)` must pass before any canary command runs. It refuses unless:
- `default` and `canary` both exist;
- neither is `neondb`, a `neon.tech` host or an empty host;
- both name the same host, port and database.

It raises `OperatorAliasError`, naming aliases and reasons only, and returns `None` when safe. Placeholder shell for the canary:

```
POSTGRES_HOST=127.0.0.1  POSTGRES_PORT=<local port>  POSTGRES_DB=<canary db, not neondb>
POSTGRES_USER=<local user>  POSTGRES_PASSWORD=<local password>
CANARY_HOST=127.0.0.1    CANARY_PORT=<same port>     CANARY_DB=<same db>
CANARY_USER=<local login>  CANARY_PASSWORD=<local password>  [CANARY_ROLE=<service role>]
```

Tests: the canary is built, refused for each production signal, and absent without a user. The preflight passes for one local database and refuses production names or hosts, an empty host, a missing alias and a split target. The real settings in a child process: same target passes the preflight; a `default` pointing elsewhere is refused. Real PostgreSQL (PG 15 and 17.11): a helper-built canary connects as `(person, service role)` to the test database and passes the preflight.

## 8. Several logins per staff account (QP-G96, migration 0069)

**Status:** implemented and tested locally (PG 15 and exact 17.11). **Pending owner review. Not applied to Neon or production.** Enforcement stays **OFF**.

**Why.** The operator aliases need one login per function (§7; `build_operator_aliases` refuses one login on two aliases). The approver therefore needs `op_<p>_approve`, `_activate`, `_promote` and `_status`, and the author needs `_version`, `_oracle` and `_certify`. 0062's `operator_identity_one_active_login_per_user` allowed one active login per account, so every other login would have been refused once enforced. This was finding C-01 of QP-G96 Agent C, confirmed by a local SQL rehearsal.

**What 0069 does:**
1. It drops `operator_identity_one_active_login_per_user`. `db_role` stays unique for all time: a name is mapped once, and a revoked name is never reused.
2. It adds a new compensating trigger, `groups_operatoridentity_append_only_trg`. The trigger refuses DELETE and every UPDATE except two: the one-time revocation (`revoked_at` NULL → set, never changed or cleared) and extending `note`. `db_role`, `user_id`, `created_at` and any later column are compared as a whole row. Before 0069, "never re-pointed" was a rule on paper only.
3. Its reverse is refused while any account holds more than one active login. Otherwise the reverse drops the trigger and re-adds the constraint.

**Unchanged:**
- Only the table owner writes the mapping, and every technical deny-list names it.
- The SECURITY DEFINER lookups key on `session_user`, and each login maps to one account.
- The 0062/0065/0068 actor triggers.
- The three-person rule compares staff accounts. One person with two `approve` logins mapped to their account cannot record the technical review and then approve the same content.

**Residual (GR-113):** TRUNCATE bypasses row triggers, and the table owner can disable the trigger.

**Tests** (`groups/test_qpg96_operator_multi_login.py`, real non-superuser logins):
- two active logins of one account both verify as that account, and neither as another;
- revoking one login leaves the other working;
- `db_role` stays unique, and a revoked name is not reused;
- re-pointing, renaming, re-dating, rewriting the note, re-activating and deleting are refused, while revoking and extending the note are allowed;
- one person with two logins cannot review and approve through the real `question_review_record` / `question_approve`;
- the 0062 trigger binds the actor through each login, and a revoked login is refused;
- the 0069 structure and its reverse guard.

RED before 0069: 8 of 9 failed, including on the unique violation `operator_identity_one_active_login_per_user`.
