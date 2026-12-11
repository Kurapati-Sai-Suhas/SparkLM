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
