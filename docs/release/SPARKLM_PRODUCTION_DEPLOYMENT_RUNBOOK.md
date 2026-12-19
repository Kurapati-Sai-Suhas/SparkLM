# SparkLM — Production Deployment Runbook (PREPARED, NOT EXECUTED)

> **Superseded in part (QP-G94/QP-G95, 2026-12-18):** leaf is now `0068_qpg94_judge0_ledger`; use `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md` and the QP-G95 closure report for current steps. GR-143: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.

**Status:** preparation only. Nothing in this runbook has been run against production. Every step marked **[AUTH]** needs a separate, explicit owner authorization at the time it is run.
**Release candidate:** branch `qp/g91-canonical-pipeline-completion`, commit `3f60987` (local only, not pushed).
**Production:** Render web service (auto-runs `python manage.py migrate --noinput` in its start command — `render.yaml:22-24`), Neon PostgreSQL **17.11**, health check `GET /healthz` (`common/health.py`).

---

## 0. Before anything [AUTH: none — owner checks]

1. Gemini (GR-143): rotation owner-confirmed complete 2026-12-12. Before deploying anything that depends on Gemini, the owner confirms the old key is deleted in the provider console and Render holds the new key. Do not rotate again.
2. Confirm Render's `JUDGE0_API_HOST = judge0-ce.p.rapidapi.com`, no `JUDGE0_URL` override, and the rotated key (done 2026-12-11 per owner).
3. Decide: Judge0 limits on production `JUDGE0_CPU_TIME_LIMIT=5`, `JUDGE0_MEMORY_LIMIT=256000` (GR-145) — recommended before certification.
4. Confirm `SPARKLM_CANONICAL_SERVING` is **unset** on Render (default OFF; D6 deferred).
5. Confirm `SPARKLM_OPERATOR_IDENTITY` is **unset** (GR-106 activation is a separate step, §7).

## 1. Push / merge [AUTH]

The release line is local only. Pushing or merging `qp/g91-canonical-pipeline-completion` to a deploy branch triggers Render's auto-deploy **and auto-migration**. Do not push until §2–§3 are done.

## 2. Neon branch rehearsal [AUTH: Neon access]

1. Create a Neon **branch** (copy-on-write) of production. Record its name.
2. On the branch, read-only: `python manage.py showmigrations groups` → record the applied leaf. [ASSUMPTION] production is at main's leaf (≤ 0054); verify.
3. Point a **non-production** alias at the branch and apply, with timeouts: `SET lock_timeout = '5s'; SET statement_timeout = '15min'`, then `migrate groups` step by step, recording each migration's duration and `pg_locks` waits.
4. Watch 0056 on the **range-partitioned** `groups_codesubmission`: eight nullable ADD COLUMNs (catalog-only) plus an FK and its index across every partition. If the FK validation or index build is too slow, ask for a split migration (`NOT VALID` + `VALIDATE CONSTRAINT`, `CREATE INDEX CONCURRENTLY` per partition) — a code change needing review.
5. Post-checks on the branch: single leaf `0066_qpg91_canonical_chain`; `makemigrations --check` clean; trigger inventory present (append-only evidence, identity triggers ×13, `groups_questionapproval_append_only_trg`, Oracle trigger v4, educational advisory-lock trigger); reverse guards present.
6. Run the read-only census on the branch (§5) to size the cutover.
7. Delete nothing; keep the branch until production is verified.

## 3. Roles and grants [AUTH: production role changes]

Apply on the branch first, then production. Existing roles (QP-G87…G90) plus:

| Role | Grant | Why |
|---|---|---|
| `learnlm_oracle_rw` | SELECT `groups_questionversion` | quality gate binds the live version |
| `learnlm_approve_rw` | SELECT `groups_questionversion`, `groups_educationalreview` | version binding, educational blocking, four-eyes |
| `learnlm_promote_rw` | SELECT `groups_questionversion`, `groups_educationalreview` | re-derivation under lock |
| `learnlm_status_rw` | SELECT `groups_questionversion`, `groups_educationalreview` | publication re-derivation |
| canonical branches | `CANONICAL_READ_GRANTS` (`_preimage_ops.py`) | **proposal, untested against a real role (GR-152)** |
| new `learnlm_certify_rw` | Exact list: `docs/PRODUCTION_ROLES_AND_GRANTS.md` §4 (QP-G95) | certification writes pass the production gate only through this role (GR-155) |
| `learnlm_census_ro` | **Right after migration 0068, and before any production `certify_language` / `oracle_execute` / `quality_gate` run:** `REVOKE ALL ON groups_judge0ledgerrun FROM learnlm_census_ro; REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;` | GR-159: production default privileges would otherwise give the census role SELECT on the ledger, including the provider tokens |
| new version-writer role | INSERT `groups_questionversion`, artifact tables | snapshots / canonical versions |
| new educational-review role | INSERT `groups_educationalreview` | `educational_review_record` |
| **every application role** | **no** write on `groups_operatoridentity` / `groups_operatoridentitypolicy` | enforced by deny-lists |

After granting, run each operator command's own privilege gate in dry-run mode on the branch to prove sufficiency and minimality.

## 4. Production migration [AUTH: production migration]

1. Take a Neon PITR point / branch immediately before (record the timestamp).
2. Choose a low-traffic window (0056 locks the submissions table briefly).
3. Deploy (auto-migrate) **or** run `migrate` manually first with the timeouts from §2.3, then deploy. Prefer manual-first so a lock timeout fails before the new code serves.
4. **Rollback = restore the PITR point / switch to the pre-migration branch.** Do NOT migrate backwards: the reverse guards (0059, 0061, 0062, 0065, 0066) deliberately refuse once evidence exists.

## 5. Read-only census [AUTH: production read]

Per `docs/HISTORICAL_CENSUS_RUNBOOK.md`: connect with the read-only census role (no table- **or column-level** write grant — the gate now checks both, F-D2), `historical_content_census --production-read-authorized --json-out …`, archive the JSON, validate against the schema. ORIGIN_UNKNOWN is never verified content.

## 6. GR-115 cutover [AUTH per step]

Nothing is rewritten. Existing approvals keep `question_version = NULL` (refused for new promotions/publications; already-published questions stay published). Per in-flight question: snapshot (version-writer role) → `quality_gate --record` (v3) → `question_review_record` → `educational_review_record` → `question_approve` (third person) → promote → publish. The six legacy-trusted questions wait for an owner decision.

## 7. Operator identity activation (GR-106) [AUTH]

Per `docs/OPERATOR_IDENTITY.md`: per-person NOINHERIT login roles granted the needed service role; per-alias `options=-c role=<service role>` (settings change, not made); owner-written mapping rows; then the policy row `enforced = true`. Use Neon's direct endpoint for operator connections [ASSUMPTION: pooler `session_user` unverified]. Until then production cannot prove a person (GR-134).

## 8. Judge0 certification campaign [AUTH: billed submissions]

Exact budget (Phase A report §6): 36 submissions per language, **180** for five languages (hard cap), + up to 180 reserve for one full re-run; polls not billed. Then the canonical Oracle (24) and quality gate (mutants × (cases + 1), explicit `--max-submissions`). Run on a non-production alias first; production certification writes need `learnlm_certify_rw`.

## 9. Activation and serving [AUTH: owner decisions]

- No activation writer exists (GR-144): canonical promotion/publication/eligibility stay refused until one is built, reviewed and authorized.
- `SPARKLM_CANONICAL_SERVING` stays **OFF** until D6 is decided, eligibility caching exists (GR-149), and at least one language is Judge0-certified.

## 10. Health checks and smoke tests (after deploy) [AUTH: deploy]

1. `GET /healthz` → 200.
2. `showmigrations groups` → leaf `0066`.
3. Learner path: open a published legacy question, Run a trivial program, Submit a correct one → graded; confirm a Judge0 call used `wait=false` (POLL) and no 400s in RapidAPI analytics.
4. Confirm `SPARKLM_CANONICAL_SERVING` unset → no canonical question served.
5. RapidAPI analytics: submissions counted, 0 unexpected 4xx.
6. Error tracking: no new 500s for 30 minutes.

## 11. Post-deployment validation checklist

- [ ] Migration leaf 0066, no drift
- [ ] Trigger inventory present
- [ ] Grants applied and gates pass in dry-run
- [ ] Census archived (if authorized)
- [ ] `/healthz` 200; learner Run/Submit OK
- [ ] Flags: canonical serving OFF, operator identity per plan
- [ ] PITR point recorded and retained
- [ ] Gemini: old key deleted and Render key updated (owner confirmation; rotation done 2026-12-12)

## 12. Production reseed

Not authorized and not required for deployment. When authorized: new canonical questions only, through the full chain (Phase A report §13 shows the local rehearsal), served only after activation + Judge0 certification + D6.
