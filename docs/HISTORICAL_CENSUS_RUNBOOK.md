# GR-97 historical content census — execution runbook (PREPARED, NOT RUN)

> **QP-G96 update (2026-12-24, Agent D, D96-01..D96-06, D96-09).** The
> command was hardened; §1, §2, §4, §5, §8, §9 and Appendix A below are
> updated to match. In short: run it through the explicit `census` alias
> (`--alias default` is refused on production); its role checks now run on
> EVERY target and cover every relation in `public` plus the Judge0 ledger;
> the collection runs in ONE `REPEATABLE READ READ ONLY` transaction; a
> schema below migration 0055 is refused by name; `servable` now excludes
> RETIRED and BLOCKED questions. The statement sequence in §2 was
> re-captured on 2026-12-24 against `wt-qpg96` (PG 15, local) — the earlier
> QP-G92 capture is superseded.

Status: **not authorized, not executed.** This runbook was prepared in
QP-G92 (Agent D) without any connection to production. Every SQL statement
below was CAPTURED, not written by hand: `call_command("historical_content_census", ...)`
was run on a local PostgreSQL 15 test database under Django's
`CaptureQueriesContext` (the same mechanism as
`groups/test_qpg88_writer_protection.py::test_the_census_reads_and_never_writes`),
on 2026-12-11, against worktree `wt-qpg91` (base `2f7efc9`). Parameters are
shown interpolated as Django logged them. Re-capture before execution if any
of `groups/historical_census.py`, `groups/deliverability.py`,
`groups/structural_types.py`, `groups/models.py` or
`groups/management/commands/_preimage_ops.py` changed (§9).

Sources: `groups/management/commands/historical_content_census.py` (command),
`groups/historical_census.py` (`collect`, `validate_evidence`),
`groups/census_schemas/historical_content_census.v1.json` (output schema).

## 1. Invocation

```bash
# Owner-authorized only. From backend/LearnLM, on the owner's own machine.
# The census connects through the explicit READ-ONLY `census` alias
# (CENSUS_*, common/operator_aliases.py, docs/FEATURE_FLAGS.md). Values are
# typed into the shell, never echoed. Recommended: personal mode
# (CENSUS_ROLE=learnlm_census_ro, the person's own NOINHERIT login, the
# DIRECT endpoint).
python manage.py historical_content_census --alias census \
    --production-read-authorized \
    --json-out <private dir outside the repo>/historical_census.json
```

* `--production-read-authorized` is REQUIRED on production (the command
  refuses without it: `refusing: a production read for the GR-97 census is
  not authorized`). Pass it only with the owner's written authorization.
* **`--alias default` is refused on production** (QP-G96 D96-01): `default`
  is the web application's own login on Render and whatever `.env` says on
  an operator machine. The old docstring's `--alias census` (F-D3) is now
  real: the alias exists when `CENSUS_USER` is set.
* **Run only after the release migration** (at least
  `0055_quality_run_question_review`; in practice the release leaf 0068),
  first on the Neon branch. Below 0055 the command refuses by name
  (`the connected schema is below migration 0055_quality_run_question_review:
  missing …`), before any privilege probe (D96-09).
* Production is recognised by database name: `describe_target` reports
  `is_production = (current_database() == 'neondb')`. The role checks no
  longer depend on that: they run on every target (§5).

## 2. Exact statement sequence

Order as executed on the production path (captured 2026-12-24 with
`describe_target` simulated as production, through a SELECT-only NOINHERIT
login with `default_transaction_read_only = on`): **74 statements** (re-captured
2026-12-25 after Agent F's F-03 fix; the first QP-G96 capture had 68). On a
non-production target the same sequence minus P1 (73). In legacy mode
(session_user = current_user) the four session-login statements W1s, W2s,
M2 and L1s are not sent (70). All are SELECT except
`BEGIN`, one `SET TRANSACTION` and the final `ROLLBACK` (asserted by
`groups/test_qpg96_census_hardening.py` and
`test_qpg88_writer_protection.py`).

**S1 — target identity** (`_preimage_ops.database_identity`)
```sql
select current_database(), current_user, version()
```

**C1–C4 — schema (D96-09)** (`census_gates.gate_census_schema`; catalog only,
no grant on `django_migrations` needed). One statement per required table or
column: `groups_qualityrun`, `groups_questionreview`,
`groups_questionapproval.quality_run_id`, `groups_questionapproval.review_id`:
```sql
SELECT to_regclass('public.' || 'groups_questionapproval') IS NOT NULL
       AND ('review_id'::text IS NULL OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute a
             WHERE a.attrelid = to_regclass('public.' || 'groups_questionapproval')
               AND a.attname = 'review_id'::text AND a.attnum > 0
               AND NOT a.attisdropped))
```

**G1–G48 — the eight-table gate, every target**
(`_preimage_ops.gate_no_write_privilege(alias, forbidden=CENSUS_FORBIDDEN)`):
for each of `groups_question`, `groups_questionapproval`, `groups_qualityrun`,
`groups_questionreview`, `groups_oracleexecution`,
`groups_referencesolution`, `groups_remediationaction`,
`groups_questionpreimage`, in that order:
```sql
select has_table_privilege(current_user, 'groups_question', 'INSERT')
select has_any_column_privilege(current_user, 'groups_question', 'INSERT')
select has_table_privilege(current_user, 'groups_question', 'UPDATE')
select has_any_column_privilege(current_user, 'groups_question', 'UPDATE')
select has_table_privilege(current_user, 'groups_question', 'DELETE')
select has_table_privilege(current_user, 'groups_question', 'TRUNCATE')
```

**R1 — who is connected (F-03)**
```sql
SELECT current_user, session_user
```

**W1 — every write on every relation in `public` (D96-03)**
(`census_gates.held_writes`): tables, partitions, views, materialised views,
foreign tables; table-level INSERT/UPDATE/DELETE/TRUNCATE/TRIGGER/REFERENCES
and column-level INSERT/UPDATE/REFERENCES; USAGE/UPDATE on sequences.
Privileges inherited through role membership are included.
```sql
SELECT c.relname, p.privilege
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
 CROSS JOIN unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                         'TRIGGER', 'REFERENCES']) AS p(privilege)
 WHERE n.nspname = 'public'
   AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
   AND (has_table_privilege(<role>, c.oid, p.privilege)
        OR (p.privilege IN ('INSERT', 'UPDATE', 'REFERENCES')
            AND has_any_column_privilege(<role>, c.oid, p.privilege)))
UNION ALL
SELECT c.relname, p.privilege
  FROM pg_catalog.pg_class c
  JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
 CROSS JOIN unnest(ARRAY['USAGE', 'UPDATE']) AS p(privilege)
 WHERE n.nspname = 'public' AND c.relkind = 'S'
   AND has_sequence_privilege(<role>, c.oid, p.privilege)
 ORDER BY 1, 2
```
(`<role>` is a bound parameter: first current_user, then — personal mode —
the session login, W1s.)

**W2 — schema/database CREATE and role attributes**
```sql
SELECT has_schema_privilege(<role>, 'public', 'CREATE'),
       has_database_privilege(<role>, current_database(), 'CREATE'),
       r.rolcreaterole, r.rolcreatedb
  FROM pg_catalog.pg_roles r
 WHERE r.rolname = <role>
```

**M1 — memberships (F-03a)**: current_user must be a member of NO role (a
NOINHERIT membership is still reachable with `SET ROLE`; on PG 16+ whatever
the grant's INHERIT/SET options). **W1s, W2s, M2 — the session login
(F-03b)**, personal mode only: W1/W2 again for session_user (its OWN
privileges; `SET ROLE NONE` reaches them), and M2: it may be a member of
current_user only.
```sql
SELECT g.rolname
  FROM pg_catalog.pg_auth_members m
  JOIN pg_catalog.pg_roles g ON g.oid = m.roleid
  JOIN pg_catalog.pg_roles u ON u.oid = m.member
 WHERE u.rolname = <role>
 ORDER BY 1
```

**L1 — no read of the Judge0 ledger (D96-02)** (`census_gates.ledger_reads`;
any SELECT, table- or column-level, `token` included)
```sql
SELECT t.name
  FROM unnest('{groups_judge0ledgerrun,groups_judge0ledgerevent}'::text[]) AS t(name)
 WHERE to_regclass('public.' || t.name) IS NOT NULL
   AND has_any_column_privilege(<role>,
                                to_regclass('public.' || t.name), 'SELECT')
 ORDER BY 1
```
(L1 for current_user; L1s for the session login in personal mode.)

**P1 — production only: the login is read-only by default**
```sql
SELECT current_setting('default_transaction_read_only')   -- must be 'on'
```

**T1–T3 — one snapshot (D96-04)** (`census_gates.read_only_snapshot`)
```sql
BEGIN
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY
SELECT current_setting('transaction_read_only'), current_setting('transaction_isolation')
-- must be ('on', 'repeatable read'); S2–S8 follow inside this transaction
```
(On a non-production target inside a caller's transaction — the test suite —
it is a savepoint with `SET TRANSACTION READ ONLY`, rolled back. On
production a caller-held transaction is refused.)

**S2 — every question** (`Question.objects.order_by("pk")`)
```sql
SELECT "groups_question"."id", "groups_question"."topic_id", "groups_question"."title", "groups_question"."content", "groups_question"."base_difficulty", "groups_question"."boilerplate_code", "groups_question"."hidden_test_cases", "groups_question"."hidden_wrapper_code", "groups_question"."status", "groups_question"."trust_state", "groups_question"."verified_language", "groups_question"."execution_contract_version" FROM "groups_question" ORDER BY "groups_question"."id" ASC
```

**S3 — deliverability candidates** (`deliverability.undeliverable_ids`)
```sql
SELECT "groups_question"."id" AS "pk", "groups_question"."execution_contract_version" AS "execution_contract_version", ("groups_question"."boilerplate_code" ->> 'python') AS "_contract_starter", (("groups_question"."boilerplate_code" ->> 'java')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'cpp')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c++')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'javascript')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'js')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y') AS "_named_elsewhere" FROM "groups_question" WHERE (NOT (UPPER("groups_question"."content"::text) LIKE UPPER('%In this problem, you are tasked with solving the%')) AND NOT ("groups_question"."hidden_test_cases" = '[]'::jsonb) AND NOT ("groups_question"."hidden_test_cases" IS NULL) AND (("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%ImmutableListNode%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%ListNode%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%Node%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%TreeNode%' OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%head%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%heada%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%headb%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%l1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%l2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%list1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%list2%') OR ("groups_question"."boilerplate_code" ->> 'java')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'cpp')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c++')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'javascript')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'js')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y'))
```

**S3/S4 status half (D96-06).** Both now also carry
`AND NOT ("groups_question"."status" IN ('RETIRED', 'BLOCKED'))`, the serving
rule's status withholding (`coding_views.NOT_SERVABLE_STATUSES`, pinned by a
test). The text below is the pre-QP-G96 capture without that clause.

**S4 — deliverable ids**
```sql
SELECT "groups_question"."id" AS "pk" FROM "groups_question" WHERE (NOT (UPPER("groups_question"."content"::text) LIKE UPPER('%In this problem, you are tasked with solving the%')) AND NOT ("groups_question"."hidden_test_cases" = '[]'::jsonb) AND NOT ("groups_question"."hidden_test_cases" IS NULL))
```

**S5 — active approved references** (canonicality then decided in Python by
`ReferenceSolution.is_canonical`, exactly one per question)
```sql
SELECT "groups_referencesolution"."id", "groups_referencesolution"."question_id", "groups_referencesolution"."language", "groups_referencesolution"."source_code", "groups_referencesolution"."review_state", "groups_referencesolution"."is_active", "groups_referencesolution"."approved_by_id", "groups_referencesolution"."approved_at", "groups_referencesolution"."source_hash", "groups_referencesolution"."origin", "groups_referencesolution"."provider", "groups_referencesolution"."model_name", "groups_referencesolution"."prompt_version", "groups_referencesolution"."specification_digest", "groups_referencesolution"."created_at", "groups_referencesolution"."updated_at" FROM "groups_referencesolution" WHERE ("groups_referencesolution"."is_active" AND "groups_referencesolution"."review_state" = 'APPROVED')
```

**S6 — successful Oracle outputs**
```sql
SELECT "groups_oracleexecution"."question_id" AS "question_id", "groups_oracleexecution"."reference_source_hash" AS "reference_source_hash", "groups_oracleexecution"."case_digest" AS "case_digest", "groups_oracleexecution"."output_digest" AS "output_digest" FROM "groups_oracleexecution" WHERE "groups_oracleexecution"."status" = 'SUCCESS'
```

**S7 — approvals per question, and those bound to a run AND a review**
```sql
SELECT "groups_questionapproval"."question_id" AS "question_id", COUNT("groups_questionapproval"."id") AS "total", COUNT("groups_questionapproval"."id") FILTER (WHERE ("groups_questionapproval"."quality_run_id" IS NOT NULL AND "groups_questionapproval"."review_id" IS NOT NULL)) AS "bound" FROM "groups_questionapproval" GROUP BY 1
```

**S8 — remediation actions per question**
```sql
SELECT "groups_remediationaction"."question_id" AS "question_id", COUNT("groups_remediationaction"."id") AS "total" FROM "groups_remediationaction" GROUP BY 1
```

**T4 — end:** `ROLLBACK` (nothing to keep).

Local capture (2026-12-25): 74 statements on the simulated production path in
personal mode (S1, C1–C4, G1–G48, R1, W1, W2, M1, W1s, W2s, M2, L1, L1s, P1,
T1–T3, S2–S8, T4). No
INSERT/UPDATE/DELETE, no DDL, no `SELECT ... FOR UPDATE/SHARE`, no temporary
table, no sequence call.

## 3. Tables and columns read

| Table | Columns | Statements |
|---|---|---|
| `groups_question` | id, topic_id, title, content, base_difficulty, boilerplate_code, hidden_test_cases, hidden_wrapper_code, status, trust_state, verified_language, execution_contract_version | S2, S3, S4 |
| `groups_referencesolution` | all 16 columns incl. **source_code** | S5 |
| `groups_oracleexecution` | question_id, reference_source_hash, case_digest, output_digest, status | S6 |
| `groups_questionapproval` | id, question_id, quality_run_id, review_id | S7 |
| `groups_remediationaction` | id, question_id | S8 |
| catalog | `current_database()`, `current_user`, `version()`, `to_regclass`, `pg_attribute`, `pg_class`, `pg_namespace`, `pg_roles`, `has_*_privilege()`, `current_setting()` | S1, C*, G*, W*, L1, P1, T* |

Not read: any learner table (`codesubmission`, mastery, users), any
QP-G87+/D-core evidence table (quality runs, reviews, versions,
certifications, educational reviews).

## 4. Output (schema `historical-content-census/v1`)

One JSON file at `--json-out` (`indent=1`, sorted keys, UTF-8), validated by
`validate_evidence` before it is written (malformed → `CommandError`,
nothing written). Top level (all required): `schema_version`
(`"historical-content-census/v1"`), `generated_at` (UTC ISO-8601), `target`
{`database`, `role`, `is_production`}, `read_only` (`true`), `summary`,
`questions[]`.

Row fields (`historical_census.ROW_FIELDS`; the schema file mirrors them):
`question_id` int, `title` str, `status` str, `trust_state` str,
`verified_language` str, `servable` bool (QP-G96 D96-06: the serving rule —
deliverable content, not structurally undeliverable, and **not RETIRED or
BLOCKED**; it does NOT apply the canonical-serving restriction S10, so a
question with an activated canonical version withheld while
`SPARKLM_CANONICAL_SERVING` is off still reads `true` — production has no
activation until `activate_version` runs), `placeholder` bool,
`execution_contract_version` str, `case_count` int, `llm_unverified_cases`
int, `untagged_cases` int, `oracle_backed_cases` int, `suite_origin` one of
`EMPTY | LLM_UNVERIFIED | ORACLE_BACKED | PARTLY_ORACLE_BACKED |
ORIGIN_UNKNOWN`, `canonical_reference_language` str|null, `approvals` int,
`bound_approvals` int, `remediation_actions` int, `statement_has_examples`
bool, `starter_languages` [str].

Summary: `questions`, `by_suite_origin{5}`, `servable`, `trusted`,
`placeholders`, `servable_with_llm_unverified_cases`,
`trusted_with_llm_unverified_cases`, `servable_origin_unknown`,
`statements_with_examples`, `approvals_without_bound_evidence`.
(Local capture on the 5-question fixture bank: `questions 5`, `EMPTY 2`,
`LLM_UNVERIFIED 1`, `ORIGIN_UNKNOWN 2`, `servable 3`, `placeholders 1`,
`servable_with_llm_unverified_cases 1`, `servable_origin_unknown 2`,
`statements_with_examples 1`.)

## 5. Required role and grants

The connection must be able to read §3 and to write nothing — **anywhere**.
Since QP-G96 the command itself enforces this on every target (§2 G*, W*,
L1), so the old manual pre-check for column-level grants (F-D2) is now a
code check; running it by hand stays a useful dry check before the day.

Minimum (owner executes; not executed here; Agent B/C own the canonical SQL
in `docs/release/qpg96_sql/`):
```sql
-- service role (exists on production as learnlm_census_ro)
GRANT CONNECT ON DATABASE neondb TO learnlm_census_ro;
GRANT USAGE ON SCHEMA public TO learnlm_census_ro;
GRANT SELECT ON groups_question, groups_referencesolution,
                groups_oracleexecution, groups_questionapproval,
                groups_remediationaction TO learnlm_census_ro;
-- GR-159/GR-183, now ENFORCED by the command (L1): production default
-- privileges give the census role SELECT on every new table
REVOKE ALL ON groups_judge0ledgerrun, groups_judge0ledgerevent
  FROM learnlm_census_ro;
-- the LOGIN the census connects with (personal: the person's own NOINHERIT
-- login granted learnlm_census_ro; legacy: learnlm_census_ro itself)
ALTER ROLE <census login> SET default_transaction_read_only = on;  -- P1, required
ALTER ROLE <census login> SET statement_timeout = '120s';
ALTER ROLE <census login> SET lock_timeout = '5s';
ALTER ROLE <census login> SET idle_in_transaction_session_timeout = '60s';
```
The command refuses (nothing read beyond the catalog, nothing written) if
the role (as `current_user`, including inherited privileges) holds:
* any INSERT/UPDATE/DELETE/TRUNCATE/TRIGGER/REFERENCES on any table,
  partition, view, materialised view or foreign table in `public`, or any
  column-level INSERT/UPDATE/REFERENCES (W1);
* USAGE/UPDATE on any sequence in `public` (W1);
* CREATE on schema `public` or on the database, or the CREATEROLE/CREATEDB
  attribute (W2);
* any SELECT on `groups_judge0ledgerrun` or `groups_judge0ledgerevent`,
  table- or column-level, `token` included (L1);
* any membership of the census role in another role (M1, F-03a), and — in
  personal mode — any write, CREATE, CREATEROLE/CREATEDB or ledger read held
  by the person login ITSELF, or any membership of it other than the census
  role (W1s, W2s, M2, L1s, F-03b);
* on production: a login whose `default_transaction_read_only` is not `on`
  (P1), or `--alias default` — refused BEFORE any query when the settings
  entry looks like production (database `neondb` or a neon.tech host,
  F-04), and again after S1.

**Personal census login (F-07).** Create it with
`docs/release/qpg96_sql/identity_02_person_logins.sql -v login=op_<person>_census`
(service role `learnlm_census_ro`; the file also sets the login's
`default_transaction_read_only = on` and the timeouts), then verify it with
`python scripts/qpg96_identity_check.py --alias census` (it requires the
read-only default; the staff mapping is INFO for the census; the legacy
shared `learnlm_census_ro` login, kept by identity_07, is INFO).

Known residual: a connection that authenticated as a superuser and then ran
`SET SESSION AUTHORIZATION` reports the new role as session_user (PostgreSQL
has no SQL view of the authenticated role). Census logins are never
superusers; Neon offers none.

## 6. Privacy and redaction

What crosses the wire (S2, S5): full statements, **hidden test cases and
expected outputs**, starters, wrapper code and **reference source code** —
the answer keys of the whole bank. They are held in the operator's process
memory only; none of them is written to the output. Therefore:

* run only from the owner's own machine, over TLS (`sslmode=require`), never
  from a shared CI runner, and never with SQL/query logging enabled
  (`DEBUG` query logging, `log_statement` on the client side);
* the output contains per-question metadata only: id, **title**,
  status/trust, counts, booleans, language names. No learner data, no
  usernames, no source, no test content. `target.role` names the database
  role (not a secret, but internal);
* the repository is public: do NOT commit the output. Keep it under the
  owner's private reports folder. For anything shared outside, drop titles:
  `python -c "import json,sys; d=json.load(open(sys.argv[1])); [r.pop('title') for r in d['questions']]; d['target']['role']='<redacted>'; json.dump(d, open(sys.argv[2],'w'), indent=1, sort_keys=True)" in.json out.json`
  (the redacted copy no longer validates against v1 — `title` is required —
  and must be labelled as a redacted derivative).

## 7. Execution-time estimate (method, no production contact here)

1. Sizes from statistics only (cheap catalog reads, as the census role, on
   the authorized day, before the run):
   ```sql
   SELECT relname, reltuples::bigint AS est_rows,
          pg_total_relation_size(oid) AS bytes
   FROM pg_class WHERE relname IN ('groups_question',
     'groups_referencesolution','groups_oracleexecution',
     'groups_questionapproval','groups_remediationaction');
   ```
2. Plans without execution: `EXPLAIN (FORMAT JSON)` (NOT `ANALYZE`) of
   S2–S8 as the census role. All are single sequential scans (S7/S8 with a
   hash aggregate); no joins.
3. Cost model: the run is transfer-bound. S2 and S5 move essentially the
   whole of `groups_question` and the active references:
   `T ≈ (bytes(S2) + bytes(S5) + rows(S6)·~200 B) / client bandwidth
   + per-question Python work (O(cases): one SHA-256 per case)`.
   Calibrate the Python term locally: seed a local database (e.g. with the
   rehearsal script's synthetic content, or the test fixtures) to N
   questions with the production mean case count, time
   `historical_content_census` locally, and scale linearly in N. Locally
   the 5-question fixture bank runs in well under a second end to end.
4. Memory: the whole S2 result is materialised (`list(...)`); peak client
   memory ≈ 2–3 × `bytes(groups_question)`.

## 8. Termination, rollback and interference

* **Rollback: none needed.** Nothing in the database changes. The only
  side effect is the output file; delete it to undo.
* **Stopping it:** Ctrl-C ends the client and its session. Server side the
  owner can `SELECT pg_cancel_backend(pid)` (then `pg_terminate_backend`)
  for the census role's pid from `pg_stat_activity`. The role-level
  `statement_timeout` (§5) bounds every statement.
* **Locks:** plain SELECTs take only `ACCESS SHARE`; they never block DML.
  They DO conflict with DDL: do not run during a deploy (Render applies
  migrations on deploy) — a migration's `ACCESS EXCLUSIVE` would queue
  behind the census, and every later query would queue behind it.
  `lock_timeout` (§5) makes the census give up instead of queueing.
* **Consistency (QP-G96 D96-04):** S2–S8 run in ONE `REPEATABLE READ READ
  ONLY` transaction (T1–T3), so every row is counted against the same
  snapshot; a write committed during the run is not seen. The transaction
  is rolled back at the end. A long snapshot holds back vacuum on the read
  tables for its duration; that is harmless for a run of minutes.
* **Refusals** (all before S2; nothing written, no file): a schema below
  0055 (C*); any write anywhere or a ledger read (G*, W*, L1) — on EVERY
  target; on production additionally the missing authorization flag,
  `--alias default`, a login not read-only by default (P1) or a caller-held
  transaction; a transaction that does not report `transaction_read_only =
  on` (T3); malformed evidence (after collection, before the file is
  written).

## 9. Pre-flight checklist (on the authorized day)

1. Owner's written authorization recorded (GR-97).
2. Re-capture the SQL locally (unchanged code ⇒ identical text) with
   Appendix A against a LOCAL test database and diff with §2.
3. Census login prepared per §5 (CENSUS_* set in the shell, `--alias
   census`); the GR-183 REVOKE run; `default_transaction_read_only = on`.
   The command re-checks all of this itself.
4. The target is at the release leaf (at least 0055; first the Neon branch).
5. No deploy/migration window; output path outside the repository.
6. Run §1; check the printed summary; verify the file with
   `validate_evidence` (the command already did) and the schema file.

## Appendix A — capture procedure (local test database only)

A temporary test module (create it OUTSIDE the repository, run it, never
commit it), run from `backend/LearnLM` with the suite's isolation plugin and
root guard:
`TEST_POSTGRES_DB=<your local test db> TEST_POSTGRES_PORT=<5432|5434> G96D_OUT=<dir> python -m pytest -q -p no:cacheprovider -p conftest --create-db -c pytest.ini --rootdir . <file>`.
It simulates production by patching `describe_target`, and connects through
a real SELECT-only NOINHERIT login (the suite's `service_login`) whose
`default_transaction_read_only` is `on`:

```python
import json, os, pathlib
from io import StringIO
import pytest
from django.core.management import call_command
from django.db import connections
from django.test.utils import CaptureQueriesContext
from groups.management.commands import _preimage_ops as ops
from groups.test_qpg94_grants_support import _execute, service_login
from groups.test_qpg96_census_hardening import READ, bank  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)

def test_capture(bank, tmp_path, monkeypatch):
    real = ops.describe_target
    monkeypatch.setattr(ops, "describe_target", lambda a: {
        **real(a), "database": "neondb", "is_production": True})
    with service_login(READ, "cap") as (alias, _s, person):
        _execute(f'ALTER ROLE "{person}" SET default_transaction_read_only = on')
        with CaptureQueriesContext(connections[alias]) as queries:
            call_command("historical_content_census", "--alias", alias,
                         "--production-read-authorized", "--json-out",
                         str(tmp_path / "c.json"), stdout=StringIO())
    out = pathlib.Path(os.environ["G96D_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "capture.json").write_text(json.dumps(
        [q["sql"] for q in queries], indent=1), encoding="utf-8")
```
Captured 2026-12-24 on PG 15: 68 statements (§2).
