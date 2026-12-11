# Operator identity (GR-106, QP-G90)

**Status:** implemented and tested on local PostgreSQL. **Not active in production.**
Activating it needs per-person database roles and explicit owner authorization.
GR-106 is therefore *partially resolved*: the mechanism exists, but production still trusts `--operator`.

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

## 4. Production activation checklist (NOT authorized; owner action)

1. **Inspect first (read-only).** List existing login roles and who holds each password. Confirm that the operator aliases use Neon's **direct (non-pooled)** endpoint.
   - [ASSUMPTION — verify against Neon documentation before relying on it] A pooled endpoint (PgBouncer, transaction mode) may not pass a startup `options` parameter.
   - Through a pooler, `session_user` is the pooled login, which is still the person's login, because the pooler connects as the same user.
2. **One login per person, per function**, holding the function role without inheriting it:
   ```sql
   CREATE ROLE op_alice LOGIN PASSWORD '<set by Alice, never shared>' NOINHERIT;
   GRANT learnlm_approve_rw TO op_alice;
   ```
   The person's alias connects as `op_alice` with `OPTIONS={'options': '-c role=learnlm_approve_rw'}`. `current_user` is then the service role, so the existing allow-list gate passes, and `session_user` stays `op_alice`.
   - This needs a small settings change to set that option per alias. It is not made in QP-G90.
3. **Map each login, as the table owner:**
   ```sql
   INSERT INTO groups_operatoridentity (db_role, user_id, created_at, note)
   VALUES ('op_alice', <alice staff id>, now(), 'ticket …');
   ```
4. **Rehearse** on a production-like copy: run every operator command once per person, and check the refusals.
5. **Enforce:**
   ```sql
   INSERT INTO groups_operatoridentitypolicy (id, enforced, changed_at, note)
   VALUES (1, true, now(), 'GR-106 activation')
   ON CONFLICT (id) DO UPDATE SET enforced = true, changed_at = now();
   ```
6. **Revoke** by setting `revoked_at` (never DELETE), then `ALTER ROLE op_x NOLOGIN`.

## 5. Limits (stated, not solved)

- A superuser or a table owner can disable triggers (GR-113). Neon's `neondb_owner` is such a role. Its use must be restricted to schema changes.
- Shared credentials defeat any login-based identity.
- Commands run on operators' machines. The Python check can be edited away; the database trigger cannot, without owner rights.
- Enforcement covers the actor columns in the table above, not every operator write (e.g. an Oracle execution records its operator only inside the free-form `executor` JSON, which `question_approve` copies into `QuestionApproval.executed_by` as an attribution label; that JSON is not checked by the trigger — QP-G90 review D-08, recorded in the register).

## 6. Tests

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
