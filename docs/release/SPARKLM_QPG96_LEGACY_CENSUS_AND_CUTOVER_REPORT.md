# SparkLM QP-G96 — Legacy Census and Cutover Report

**Date:** 2026-12-25 · **Branch:** `qp/g96-real-certification-release` (local)

**Headline:** the **production census was NOT PERFORMED**, and the **legacy cutover was NOT PERFORMED.** QP-G96 hardened the census code, rehearsed it locally and prepared the production procedure. Running it needs owner authorisation after the migration (§4).

**Evidence labels:** TESTED LOCALLY · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN

## 1. Status

| Item | Status | Label |
|---|---|---|
| Census code hardened (D96-01…09, review F-03/F-04/F-07/F-13/F-13b) | Done | TESTED LOCALLY (PG 15 and PG 17.11) |
| Census rehearsal on synthetic data, through a SELECT-only read-only login | Done; identical results on PG 15 and PG 17.11 | TESTED LOCALLY, not production evidence |
| Cutover sizing SQL (K0–K8), read-only | Prepared and run locally | TESTED LOCALLY |
| Census-role membership preflight (F-16 / GR-214) | `qpg96_sql/05_census_membership_preflight_readonly.sql` | TESTED LOCALLY (exit 0, 0 rows) |
| Census on a Neon branch | — | NOT RUN |
| **Production census** | — | **NOT PERFORMED** |
| **Legacy cutover (GR-115)** | — | **NOT PERFORMED** |

## 2. What the hardening guarantees (all TESTED LOCALLY)

1. **A census alias of its own (D96-01).** The census runs through `census`, never through `manage.py`'s default alias, which is production.
2. **One read-only REPEATABLE READ snapshot.** Every count comes from the same moment.
3. **The write check covers every relation.** The census refuses if its role holds any table- or column-level write, any membership in another role, or any dangerous attribute. Since F-16, membership in *any* role is a refusal; see GR-214 for the production consequence.
4. **The session login is checked.** The authenticated login must be the census role or a personal census login. A `SET ROLE` cannot fake it.
5. **The Judge0 ledger is off-limits.** The census refuses if it can read `groups_judge0ledgerrun` or `groups_judge0ledgerevent`, which hold provider tokens.
6. **Servable semantics are explicit.** ORIGIN_UNKNOWN content is never counted as verified.
7. **No census below 0055.** The census refuses before the migration, and needs 0057, 0064 and 0067 (D96-09).

**Tests:**
- `groups/test_qpg96_census_hardening.py`;
- the related 17-file set: PG 17.11 993 passed; PG 15 992 passed and 1 skipped (a PG 16+-only identity test).

The final full suites include all of these; see `SPARKLM_QPG96_TEST_EVIDENCE_INDEX.md`.

## 3. Cutover design (DOCUMENTED ONLY; from `SPARKLM_QPG96_LEGACY_CENSUS_AND_CUTOVER_PLAN.md` §4)

- **Nothing is rewritten.** Approvals made before versioning keep `question_version = NULL`. They cannot be used for new promotions or publications. Questions already published stay published.
- **Per in-flight question,** the route is:
  1. version snapshot (version-writer role);
  2. `quality_gate --record`;
  3. `question_review_record`;
  4. `educational_review_record`;
  5. `question_approve` (third person);
  6. promote;
  7. publish.
- **The six legacy-trusted questions** wait for an owner decision. Under the reset strategy they are retired with the rest of the old bank (reset R4).

## 4. Production order (OWNER APPROVAL REQUIRED; each step separately)

1. Migrate to 0069, apply the grants, then the census REVOKEs, then validate (runbook §3).
2. Run `05_census_membership_preflight_readonly.sql`. Revoke any extra membership of `learnlm_census_ro`.
3. Run the census once, through the census alias, with the production-read authorisation flag. Archive the JSON. Whether the aggregate JSON stays tracked in the public repository is decision D96-08 / GR-210.
4. Size the cutover with K0–K8, then decide the reset R1–R4 (`SPARKLM_QPG96_PRODUCTION_QUESTION_BANK_RESET_PLAN.md`).

## 5. Open items

- **GR-214:** production role memberships of the census role are unknown until the preflight runs.
- **GR-210:** where the census output may be stored.
- **D96-02:** the census gate checks writes, not reads. The ledger REVOKE (Part C check) and the verifier cover this in the meantime.
