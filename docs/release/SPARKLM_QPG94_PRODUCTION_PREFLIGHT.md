# SparkLM — QP-G94 Production Preflight (PREPARED, NOT EXECUTED)

> **QP-G95 update (2026-12-18):** the reverse-guard list now includes 0056. GR-155 and GR-156 work and the D-02 limits-check fix are in QP-G95; see `SPARKLM_QPG95_PRODUCTION_PATH_CLOSURE_REPORT.md`.

**Status:** preparation only.
- Nothing here has been run against production.
- No Judge0 request was made in QP-G94.
- Every step marked **[AUTH]** needs its own explicit owner authorisation when it is run.

**Release candidate:**
- branch `qp/g94-activation-certification-readiness` (local only, not pushed);
- base `d31be48` (QP-G93), which builds on `3f60987` (Phase A);
- the QP-G94 commit hash is in the readiness report and `git log`.

**Production:**
- Render web service; its start command runs `migrate --noinput` on every deploy;
- Neon PostgreSQL 17.11;
- health check `GET /healthz`.

This preflight **adds to** `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md` (QP-G93). It replaces that runbook's §0.3, §2.5, §3, §8 and §9, and its leaf `0066`.

---

## 0. Go / no-go summary

| Gate | State | Blocks |
|---|---|---|
| Local code and tests | **GO**: full suite green on PG 15 and the exact PG 17.11 image; every review finding handled | — |
| Gemini key | Rotation **done** (owner, 2026-12-12). Old-key deletion and Render update await owner confirmation. | Gemini-dependent features until confirmed |
| Provider accepts 5.0 s / 256,000 KB | **UNKNOWN** until one unbilled `runtime_identity --check` (GR-158) | **Deploy** (learner grading would fail if the provider maxima were lower) |
| Five-language Judge0 certification | **NOT DONE**: campaign prepared, budget 298 max, not authorised | Canonical activation, promotion, serving |
| Writers that refuse production outright (GR-155) | open | Canonical/cutover workflow on production |
| Operator aliases and per-person logins (GR-156) | open (settings change) | Operator identity, role separation in production |
| Roles and grants | prepared and proved locally, **not applied** | Every operator write on production |

**Verdict for production: NO-GO today.** Deploying the code is a separate decision. It is technically possible once the GR-158 check passes and the migrations are rehearsed. The canonical workflow cannot run on production until GR-155, GR-156, the roles and a certification exist.

## 1. Before anything [AUTH: none — owner checks]

1. Gemini: confirm the old key is deleted in Google's console and that Render holds the new key. Do not rotate again.
2. Render: `JUDGE0_API_HOST = judge0-ce.p.rapidapi.com`, no `JUDGE0_URL` override, and the rotated Judge0 key (working since 2026-12-11).
3. Render: `JUDGE0_CPU_TIME_LIMIT` and `JUDGE0_MEMORY_LIMIT` **unset**. The code default 5.0 s / 256,000 KB now applies everywhere (GR-145). A different value changes the runtime identity and requires re-certification.
4. Render: `SPARKLM_CANONICAL_SERVING`, `SPARKLM_OPERATOR_IDENTITY` and `SPARKLM_ELIGIBILITY_CACHE_TTL` **unset** (all OFF).
5. Render (QP-G95 review M-2): no `<ALIAS>_*` variable (REMEDIATE, PREIMAGE, HIDDENTEST, CONTRACT, BOILERPLATE, ORACLE, APPROVE, PROMOTE, STATUS, VERSION, CERTIFY, EDUCATE, ACTIVATE) and no `CANARY_*` variable is set on the web service. Since QP-G95 (GR-156) a partial or invalid one stops settings from loading, which takes the site down on deploy.

## 2. Provider limits check (GR-158) [AUTH: 7 metadata GETs, not billed]

Run on an operator machine, against any **non-production** database alias. It reads the provider's metadata only: no submission and no write unless `--record`.

```
python manage.py runtime_identity --check --alias <NON-PROD-ALIAS>
```

**GO if** no line reads `exceeds the provider's max_cpu_time_limit` / `max_memory_limit`, and each language shows its pinned runtime (Python 3.11.2, Node 12.14.0, OpenJDK 13.0.1, GCC 9.2.0 ×2). **NO-GO otherwise**: every learner submission would be rejected after deploy.

## 3. Neon branch rehearsal [AUTH: Neon access]

As runbook §2, with the QP-G94 additions:
- **Leaf** after migrate: `0068_qpg94_judge0_ledger`. The tests run `makemigrations --check` under test settings; it is clean.
- **0067** creates `groups_lock_question_for_activation(bigint)`, a SECURITY DEFINER function with a pinned `search_path`; EXECUTE is revoked from PUBLIC. Check it is owned by the table owner.
- **0068** creates `groups_judge0ledgerrun` and `groups_judge0ledgerevent`, with append-only triggers that refuse UPDATE and DELETE, and a reverse guard that refuses while a run exists. Both tables are empty on production: no lock concern.
- Post-checks: the trigger inventory from runbook §2.5, plus both ledger triggers and the 0067 function.

## 4. Roles and grants [AUTH: production role changes]

Use `docs/PRODUCTION_ROLES_AND_GRANTS.md` §4 (exact SQL) and §6 (validation queries). It **replaces** runbook §3's untested proposal. QP-G94 proved every list against real non-superuser roles on PG 15, 17.11 and 17.12: sufficient, minimal, and no excess write. Additions since Agent D's proof:
- `judge0_ledger reconcile|abandon` runs as `learnlm_oracle_rw` or `learnlm_certify_rw`. No new grant: both lists already hold `LEDGER_OPERATOR_GRANTS`.
- Every role's deny-list forbids UPDATE, DELETE and TRUNCATE on both ledger tables. A role holding any of them fails every production gate. Check with `has_table_privilege` per §6.

## 5. Production migration and deploy [AUTH: production migration + push/merge]

As runbook §4 and §1. Take a PITR point first. Prefer migrating manually with `lock_timeout` before the new code serves. Rollback means restoring the PITR point: the reverse guards (0056, 0059, 0061, 0062, 0065, 0066, 0068) refuse once evidence exists.

**Behaviour change for learners (GR-145/GR-158):** every grading submission now sends `cpu_time_limit=5.0` and `memory_limit=256000`. §2 must have passed.

## 6. Judge0 certification campaign [AUTH: up to 298 billed submissions]

Run on a **non-production** alias first. Exact commands and the budget table are in `docs/JUDGE0_RUNNER.md` ("QP-G94: the canary and the complete budget"):
- certify 5 × `--max-submissions 40`;
- Oracle `--max-submissions 28`;
- gate `--max-submissions 70`;
- total **298 max, ≈ $0.51**; expected 220, ≈ $0.37.

Safety properties, all tested locally:
- an intent is committed before each POST;
- a lost answer is a SAFE STOP, never re-sent automatically;
- the budget holds across restarts;
- one process per run;
- operator abandon/reconcile is refused while a run executes;
- a run closed mid-flight stops before its next request.

`certify_language` refuses to move a certified configured runtime unless `--accept-identity-change` is passed. Production certification writes are still refused outright (GR-155).

## 7. Activation, promotion, serving [AUTH: owner decisions]

- `activate_version` exists. It is a dry run by default; `--apply --confirm` writes one append-only row under the question lock. It refuses when the host clock is not later than the activation in force: **keep NTP on operator hosts**.
- **Three distinct people** per canonical question: technical reviewer, educational reviewer, approver (GR-153).
- No production activation until a language is Judge0-certified and the question has its full three-person approval.
- `SPARKLM_CANONICAL_SERVING` stays **OFF** (D6). The eligibility cache exists and is OFF by default.

## 8. After deploy [AUTH: deploy]

As runbook §10, with leaf `0068`. Also check:
- a graded submission's provenance shows `cpu_time_limit 5.0 EXPLICIT`;
- RapidAPI shows no 4xx for limit rejections.

## 9. What is NOT in this preflight

- No historical census (GR-97): it needs a production read authorisation (runbook §5).
- No legacy cutover (`docs/LEGACY_APPROVAL_CUTOVER.md`) and no operator identity switch-on (`docs/OPERATOR_IDENTITY.md` §4).
- No production reseed.
