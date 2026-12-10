# Runtime identity snapshots

Each file is the output of

```
python manage.py runtime_identity --json <file>
```

The command reads the provider's metadata only (`/about`, `/config_info`, `/languages/{id}`) and never submits code.

## `judge0-rapidapi-2026-10-04.json`

| | |
|---|---|
| Provider | `judge0-rapidapi` (`judge0-ce.p.rapidapi.com`), Judge0 1.14.0 |
| Runtimes | Python 3.11.2 (92), Java OpenJDK 13.0.1 (62), C++ GCC 9.2.0 (54), C GCC 9.2.0 (50), JavaScript Node.js 12.14.0 (63). All match `common.languages.EXPECTED_RUNTIMES` |
| Assurance | **MONITORED** at the moment of observation. Never PINNED: the RapidAPI image cannot be observed or pinned |
| Flagged | The provider reports `enable_wait_result: false` while SparkLM uses WAIT mode. Whether `wait=true` is honoured is **BLOCKED — PROVIDER CAPACITY** (submission quota 0) |

### Limits

The limits in this file come from the machine that ran the probe. Its `.env` sets `JUDGE0_CPU_TIME_LIMIT` and `JUDGE0_MEMORY_LIMIT` explicitly, equal to the provider's defaults (5 s, 256000 KB), so they are recorded as EXPLICIT.

The production service's limit configuration is not visible from this repository. Production must therefore record its own identity: after deploying, run `runtime_identity --record`, then on a schedule.

### Status

This file is evidence of what the provider said. It is not a recorded identity: nothing was written to any database.
