# Operator identity (GR-106, QP-G90)

**Status:** implemented and tested on local PostgreSQL. **Not active in production.** Enforcement is **OFF**.
Activating it needs per-person database roles, a settings change and explicit owner authorization.
GR-106 is therefore *partially resolved*: the mechanism exists, but production still trusts `--operator`.
QP-G94 (GR-134): the production arrangement (person logins with `NOINHERIT` and `-c role=<service role>`) is now proved on local PG 15 and on the exact production version 17.11 (§4.1). Neon's pooler is still unverified (§4.2).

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
| `groups_operatoridentity` | Maps a personal login (`db_role`) to a staff account. `db_role` is unique for all time, and each account has at most one active login. A row is revoked by setting `revoked_at`; it is never re-pointed. |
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

Run as the database owner, on the Neon **branch** first. `<person>` is a short lowercase name, for example `op_alice`. A person who performs two functions (for example the technical reviewer who also authors) gets **one login per function**. Then each login maps to exactly one staff account, and the three-person rule holds between logins.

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

One row per person login. `db_role` is unique for all time, and each staff account has at most one **active** login per row. Check after inserting:

```sql
SELECT i.db_role, u.username, i.revoked_at FROM groups_operatoridentity i
JOIN groups_user u ON u.id = i.user_id ORDER BY 1;
```

### 4.5 Django alias settings (code change, not made)

Each operator alias connects as the person and assumes the service role at startup. Today `settings.py` defines `oracle`, `approve`, `promote`, `status` (and the repair aliases) with `OPTIONS: {}`, and has **no** aliases for `version`, `certify`, `educate` or `activate`. Proposed change, per alias (example for `approve`):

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
- **One person.** `UPDATE groups_operatoridentity SET revoked_at = now() WHERE db_role = 'op_x';` then `ALTER ROLE op_x NOLOGIN;`. Never DELETE a mapping row; the 0062 reverse guard refuses to drop the mechanism while rows exist.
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
