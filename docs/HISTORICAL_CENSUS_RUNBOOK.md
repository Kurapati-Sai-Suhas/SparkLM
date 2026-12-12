# GR-97 historical content census — execution runbook (PREPARED, NOT RUN)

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
# Owner-authorized only. From backend/LearnLM, with the production .env whose
# DEFAULT alias is the read-only census role (settings.py: "`default` — which
# is the census role").
python manage.py historical_content_census \
    --json-out reports/historical_census.json \
    --production-read-authorized
```

* `--production-read-authorized` is REQUIRED on production (the command
  refuses without it: `refusing: a production read for the GR-97 census is
  not authorized`). Pass it only with the owner's written authorization.
* `--alias` defaults to `default`. **Doc defect (F-D3):** the command's
  docstring shows `--alias census`, but `LearnLM/settings.py` defines no
  `census` alias (only `default` + the operator aliases); that invocation
  would fail with `ConnectionDoesNotExist`. Use the default alias.
* Production is recognised by database name: `describe_target` reports
  `is_production = (current_database() == 'neondb')`.

## 2. Exact statement sequence

Order as executed. All statements are SELECT (asserted by the existing test).
Autocommit: each statement is its own snapshot (see §8).

**S1 — target identity** (`_preimage_ops.database_identity`)
```sql
select current_database(), current_user, version()
```

**G1–G32 — production only: the role must hold NO write privilege**
(`_preimage_ops.gate_no_write_privilege(alias, forbidden=CENSUS_FORBIDDEN)`;
one statement per table × privilege, in this order):
```sql
select has_table_privilege(current_user, 'groups_question', 'INSERT')
select has_table_privilege(current_user, 'groups_question', 'UPDATE')
select has_table_privilege(current_user, 'groups_question', 'DELETE')
select has_table_privilege(current_user, 'groups_question', 'TRUNCATE')
-- ... the same four for, in order:
--   groups_questionapproval, groups_qualityrun, groups_questionreview,
--   groups_oracleexecution, groups_referencesolution,
--   groups_remediationaction, groups_questionpreimage
```
(32 statements; any `true` → refusal `this operation must hold no write
privilege, but the connected role holds: ...`. Captured locally as the
superuser, where it refused as designed.)

**S2 — every question** (`Question.objects.order_by("pk")`)
```sql
SELECT "groups_question"."id", "groups_question"."topic_id", "groups_question"."title", "groups_question"."content", "groups_question"."base_difficulty", "groups_question"."boilerplate_code", "groups_question"."hidden_test_cases", "groups_question"."hidden_wrapper_code", "groups_question"."status", "groups_question"."trust_state", "groups_question"."verified_language", "groups_question"."execution_contract_version" FROM "groups_question" ORDER BY "groups_question"."id" ASC
```

**S3 — deliverability candidates** (`deliverability.undeliverable_ids`)
```sql
SELECT "groups_question"."id" AS "pk", "groups_question"."execution_contract_version" AS "execution_contract_version", ("groups_question"."boilerplate_code" ->> 'python') AS "_contract_starter", (("groups_question"."boilerplate_code" ->> 'java')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'cpp')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c++')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'javascript')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'js')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y') AS "_named_elsewhere" FROM "groups_question" WHERE (NOT (UPPER("groups_question"."content"::text) LIKE UPPER('%In this problem, you are tasked with solving the%')) AND NOT ("groups_question"."hidden_test_cases" = '[]'::jsonb) AND NOT ("groups_question"."hidden_test_cases" IS NULL) AND (("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%ImmutableListNode%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%ListNode%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%Node%' OR ("groups_question"."boilerplate_code" ->> 'python')::text LIKE '%TreeNode%' OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%root2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%tree2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%head%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%heada%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%headb%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%l1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%l2%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%list1%') OR UPPER(("groups_question"."boilerplate_code" ->> 'python')::text) LIKE UPPER('%list2%') OR ("groups_question"."boilerplate_code" ->> 'java')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'cpp')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c++')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'c')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'javascript')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y' OR ("groups_question"."boilerplate_code" ->> 'js')::text ~  E'\\y(ImmutableListNode|ListNode|Node|TreeNode)\\y'))
```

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

Local capture: 8 statements (S1–S8) on a non-production target; 40 on
production (S1, G1–G32, S2–S8). No INSERT/UPDATE/DELETE, no DDL, no
`SELECT ... FOR UPDATE/SHARE`, no temporary table, no sequence call.

## 3. Tables and columns read

| Table | Columns | Statements |
|---|---|---|
| `groups_question` | id, topic_id, title, content, base_difficulty, boilerplate_code, hidden_test_cases, hidden_wrapper_code, status, trust_state, verified_language, execution_contract_version | S2, S3, S4 |
| `groups_referencesolution` | all 16 columns incl. **source_code** | S5 |
| `groups_oracleexecution` | question_id, reference_source_hash, case_digest, output_digest, status | S6 |
| `groups_questionapproval` | id, question_id, quality_run_id, review_id | S7 |
| `groups_remediationaction` | id, question_id | S8 |
| catalog | `current_database()`, `current_user`, `version()`, `has_table_privilege()` | S1, G* |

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
`verified_language` str, `servable` bool, `placeholder` bool,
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

The connection must be able to read §3 and to write nothing.

Minimum (owner executes; not executed here):
```sql
-- role name is the owner's choice; LOGIN with a password the owner holds
GRANT CONNECT ON DATABASE neondb TO <census_role>;
GRANT USAGE ON SCHEMA public TO <census_role>;
GRANT SELECT ON groups_question, groups_referencesolution,
                groups_oracleexecution, groups_questionapproval,
                groups_remediationaction TO <census_role>;
ALTER ROLE <census_role> SET default_transaction_read_only = on;
ALTER ROLE <census_role> SET statement_timeout = '120s';
ALTER ROLE <census_role> SET lock_timeout = '5s';
ALTER ROLE <census_role> SET idle_in_transaction_session_timeout = '60s';
```
and NO INSERT/UPDATE/DELETE/TRUNCATE — at table **or column** level — on
the eight `CENSUS_FORBIDDEN` tables (`groups_question`,
`groups_questionapproval`, `groups_qualityrun`, `groups_questionreview`,
`groups_oracleexecution`, `groups_referencesolution`,
`groups_remediationaction`, `groups_questionpreimage`), and no membership in
any role that has them.

**Gate gap (F-D2, verified locally on PG 17.11):** the command's gate uses
`has_table_privilege`, which is `false` for a role that holds only a
COLUMN-level grant (e.g. `GRANT UPDATE (status) ON groups_question`) —
exactly how the production operator roles are scoped. Such a role would
pass the gate. Until the gate is fixed (patch proposed in the QP-G92 Agent D
report: use `has_any_column_privilege` for INSERT/UPDATE), the operator must
run this manual pre-check as the census role and require every value
`false`:
```sql
SELECT t, p, has_table_privilege(current_user, t, p)
          OR (p IN ('INSERT','UPDATE')
              AND has_any_column_privilege(current_user, t, p)) AS holds
FROM unnest(ARRAY['groups_question','groups_questionapproval',
                  'groups_qualityrun','groups_questionreview',
                  'groups_oracleexecution','groups_referencesolution',
                  'groups_remediationaction','groups_questionpreimage']) t,
     unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE']) p
ORDER BY 1, 2;
SHOW default_transaction_read_only;   -- must be "on"
```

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
* **Consistency:** the statements run in autocommit, each with its own
  snapshot; a write between S2 and S7 can make one row's counts disagree
  with another's. Run in a quiet window and record the
  `pg_stat_database.xact_commit` value before and after; if it moved for
  writes to the read tables, re-run. (Code improvement, proposed: wrap
  `collect` in one `REPEATABLE READ READ ONLY` transaction.)
* **Production-mode refusals** (all before S2): missing authorization flag;
  any table-level write privilege (G1–G32); malformed evidence (after
  collection, before the file is written).

## 9. Pre-flight checklist (on the authorized day)

1. Owner's written authorization recorded (GR-97).
2. Re-capture the SQL locally (unchanged code ⇒ identical text) with
   Appendix A against a LOCAL test database and diff with §2.
3. Census role prepared per §5; manual privilege pre-check all `false`;
   `default_transaction_read_only = on`.
4. No deploy/migration window; output path outside the repository.
5. Run §1; check the printed summary; verify the file with
   `validate_evidence` (the command already did) and the schema file.

## Appendix A — capture procedure (local test database only)

A temporary test module (create it, run it, delete it; never commit it) in
`backend/LearnLM/groups/`, run with the suite's isolation
(`TEST_POSTGRES_DB=<your local test db> python -m pytest -q -p no:cacheprovider --reuse-db <file>`):

```python
import json
from io import StringIO
import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from groups.test_qpg88_writer_protection import census_bank, staff, topic  # noqa: F401

@pytest.mark.django_db
def test_capture(census_bank, tmp_path):
    from groups.management.commands import _preimage_ops as ops
    from groups.management.commands.historical_content_census import CENSUS_FORBIDDEN
    with CaptureQueriesContext(connection) as command_queries:
        call_command("historical_content_census", "--json-out",
                     str(tmp_path / "c.json"), stdout=StringIO())
    with CaptureQueriesContext(connection) as gate_queries:
        try:
            ops.gate_no_write_privilege("default", forbidden=CENSUS_FORBIDDEN)
        except ops.GateFailure:
            pass                       # the local superuser holds writes
    print(json.dumps({"command": [q["sql"] for q in command_queries],
                      "gate": [q["sql"] for q in gate_queries]}, indent=1))
```
