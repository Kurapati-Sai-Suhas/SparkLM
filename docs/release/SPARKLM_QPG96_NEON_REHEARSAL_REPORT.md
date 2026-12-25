# SparkLM QP-G96 — Neon Rehearsal Report

**Date:** 2026-12-25 · **Branch:** `qp/g96-real-certification-release` (local)

**Headline: NEON BRANCH = NOT RUN. PRODUCTION = NOT RUN.** The owner's decision was "Neon: prepare only". No Neon branch was created, no Neon credential was requested or used, and nothing connected to Neon. Everything below was **TESTED LOCALLY** on an exact PostgreSQL 17.11 container set up to imitate Neon.

The full procedure, its expected outputs and the go/no-go criteria are in `SPARKLM_QPG96_NEON_REHEARSAL_PLAN.md`.

## 1. What was rehearsed locally

The setup imitated Neon as closely as possible:
- a non-superuser NOLOGIN owner stand-in, equivalent to `neondb_owner`;
- the production default privilege that grants SELECT to the census role;
- the pilot role as an INHERIT member of the census role;
- 300,000 and 1,500,000 submissions over 24 range partitions.

| Check | Result | Label |
|---|---|---|
| Migrations 0055 → 0069, applied one at a time with `lock_timeout 5s` and `statement_timeout 15min` | 17 applied; total ≈ 5–6 s (runs 1–2), ≈ 32 s through the driver with cold caches (run 3) | TESTED LOCALLY |
| Lock-timeout probe (a reader holding submissions) | 0056 refused after ≈ 5.1 s; the whole migration rolled back; `--resume` then applied the rest | TESTED LOCALLY |
| Driver safety (`qpg96_branch_migrate.py`) | Refused (exit 2): `default` alias, wrong owner, unlisted remote host, production host prefix, `-pooler` endpoint, an unreviewed migration, a second `--apply` without `--resume` | TESTED LOCALLY |
| Inventory after 0069 | 17 migrations, 50 triggers, 24/24 partition clones, 21 functions (4 SECURITY DEFINER with a pinned `search_path`) | TESTED LOCALLY |
| `10_roles_and_grants.sql` and `20_census_revokes.sql` | Idempotent; Part A alone is refused by the file's own assertion | TESTED LOCALLY |
| `30_post_grant_validation.sql` | V1 21 rows; V3 0 rows; token readable only by certify and oracle; byte-identical across databases | TESTED LOCALLY |
| Verifier `scripts/qpg96_neon_verify.py` | `--stage migrations` 6/6; `--stage grants` 20/20. Refused 6 unsafe invocations. Failed 4 checks with injected over-grants, and passed after the fix | TESTED LOCALLY |
| Census-membership preflight `05_…` (F-16) | Exit 0, 0 rows on the rehearsal database | TESTED LOCALLY |

## 2. Independent verification (Agent F)

On exact PG 17.11, the reviewer re-ran the package without the authors' help:
- verifier 6/6, then 20/20 after the grants;
- 50 triggers;
- `10_roles_and_grants.sql` identical to the module that generates it (157 lines each).

Review findings F-05 (verifier connection safety), F-06 and F-11 were fixed and re-verified. The package tests are `groups/test_qpg96_neon_package.py` (55 tests).

## 3. Decisions the rehearsal surfaced (OWNER APPROVAL REQUIRED)

- **B-1:** the census and pilot roles can read the operator-identity tables through the default privilege. `20_census_revokes.sql` Part B revokes that.
- **B-2:** the census can also read the other new tables, as it already reads submissions. Keep this or revoke it?
- **B-4 / E-G96-01:** migrate production **manually first**, with the driver, in a quiet window. Render's start command migrates with no `lock_timeout`, and 0056/0057 need ACCESS EXCLUSIVE on the submissions table. The fixed order is migrate → grants → census REVOKEs → validate → merge/deploy.
- **GR-214:** the hardened census refuses a census role that belongs to any other role. Run the `05_…` preflight before the census.

## 4. What only a real Neon branch can show (NOT RUN)

- Neon compute size, cold start, latency, and real row and partition counts.
- `neondb_owner`'s exact privileges and any extra default-privilege rules.
- Whether `-c role=` works on the direct endpoint, which operator identity needs.
- The real legacy grants of the existing roles.

## 5. Next step

The owner creates a branch and authorises plan §4–§6. Archive the outputs labelled **NEON BRANCH**, then decide go/no-go for production against plan §8.
