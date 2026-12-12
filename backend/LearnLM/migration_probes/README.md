# Migration probes (opt-in, QP-G90)

These tests migrate the `groups` schema backwards and forwards, so they run
ONLY on their own disposable local database and are never collected by
`pytest groups common`.

* Database: `learnlm_g90_probe_migrations` (override with `SPARKLM_PROBE_DB`;
  the name must start with `learnlm_g90_probe`). Local Docker Postgres only:
  the root `conftest.py` refuses any non-local host.
* Opt-in: every probe is skipped unless `SPARKLM_MIGRATION_PROBE=1`, and
  skipped if any test outside this directory is in the same session.

Run from `backend/LearnLM` (Git Bash), first time with `--create-db`, then
`--reuse-db`:

```bash
SPARKLM_MIGRATION_PROBE=1 \
  ../../../LearnLM/backend/.venv/Scripts/python.exe -m pytest -q \
  -p no:cacheprovider --create-db migration_probes
```

What it covers: single leaf and no conflicts; no model drift on a fresh
database; upgrade from a QP-G88-only and a D-core-only database; the full
round trip from `0054`; triggers firing after the round trip; the `0061`
D-core reverse guard refusing `migrate groups 0059` per evidence category;
`0059` refusing on QP-G88 evidence alone.

QP-G91/92 (`test_g91_migration_probe.py`): prints the exact server version;
derives the leaf and every node after the QP-G90 leaf `0065`; records
representative rows in every evidence table (derived from the 0061/0065
guards and `question_writers.EVIDENCE_WRITERS`: legacy NULL-version
approvals, binding-v2 runs, v3 bound runs, certification headers, Oracle
rows, activations, D-core rows), migrates down to `0065`, snapshots every
`groups_*` row (content and `xmin`), upgrades to the leaf and asserts no row
was rewritten and the catalog equals a fresh database's; and exercises the
`0066` reverse guard (empty database reverses; a run recording a runtime
identity refuses, nothing unapplied).

Per PostgreSQL target (local Docker; ports are the QP-G91 containers):

```bash
# PG 15 (learnlm_postgres, 5432), PG 17.12 (learnlm_pg17_g90, 5433),
# PG 17.11 (learnlm_pg1711_g91, 5434)
TEST_POSTGRES_PORT=5434 SPARKLM_MIGRATION_PROBE=1 \
  SPARKLM_PROBE_DB=learnlm_g91_probe_pg1711 \
  ../../../LearnLM/backend/.venv/Scripts/python.exe -m pytest -q -s \
  -p no:cacheprovider --create-db migration_probes
```
