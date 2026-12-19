# SparkLM — QP-G95 Owner Action and Canary Checklist (2026-12-19)

Every item below needs **you**, in this order. Nothing here has been done for you:
- no Judge0 request;
- no production or Neon connection;
- no grants, no Render change, no flag;
- no push, merge or deploy.

Never paste a key, password, token or connection string into a chat. Type keys only into your own terminal.

## Step 1 — Confirm the Gemini key status (GR-143), 2 minutes, free

| # | What | How to confirm |
|---|---|---|
| 1a | The old (exposed) Gemini key is deleted or disabled in Google's console. Rotation itself was done on 2026-12-12. | Reply in words: "old Gemini key deleted, &lt;date&gt;" |
| 1b | Render holds the new key | Render → service → Environment shows `GEMINI_API_KEY` updated on/after 2026-12-12. Do not copy the value. |

## Step 2 — Decide the canary (two separate authorisations)

The canary is the **first real five-language Judge0 certification**. It runs on a **local, non-production database** on your machine, never production. Its results do **not** make any production question eligible.

| # | Authorisation | Cost | What you say |
|---|---|---|---|
| 2a | **Metadata check only** (`runtime_identity --check` against the live provider) | Free: 7 GETs, no submissions | "Authorise the unbilled Judge0 metadata check" |
| 2b | **The canary campaign**: certify 5 languages + Oracle + quality gate | **At most 298 billed submissions ≈ $0.51** (expected 220 ≈ $0.37; worst-case plan 269 ≈ $0.46) | "Authorise the QP-G95 canary, maximum 298 submissions" |

**Why 2a matters even without the campaign.** Learner grading now always sends a 5.0 s CPU and 256,000 KB memory limit. The check confirms Judge0 accepts both. Since QP-G95 it **fails** if Judge0 does not report its maximums at all (D-02, GR-178). Without this check, deploying could make every learner submission fail.

### How the canary runs (you run it; full detail in `docs/QPG95_CANARY_EXECUTION_PLAN.md`)

From `wt-qpg95/backend/LearnLM`, with the project's Python. **Never use `manage.py`**: its default database is production.

```
DB=learnlm_g95_canary
RUN=<a folder you keep, e.g. C:/Users/<you>/sparklm_canary_runs/learnlm_g95_canary>
python scripts/qpg95_canary_campaign.py prepare --db $DB --run-dir "$RUN"   # no network
python scripts/qpg95_canary_campaign.py plan    --db $DB --run-dir "$RUN"   # no network; prints the exact live commands
# live part: only after authorisation 2b
export JUDGE0_API_KEY=<type it here, in your own terminal>
export SPARKLM_CANARY_LIVE=1
for L in python javascript java c cpp; do
  python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage certify --language $L \
      --owner-authorized-campaign "QP-G95 canary 298" || break
done
python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage oracle --owner-authorized-campaign "QP-G95 canary 298"
python scripts/qpg95_canary_campaign.py execute --db $DB --run-dir "$RUN" --stage gate   --owner-authorized-campaign "QP-G95 canary 298"
unset SPARKLM_CANARY_LIVE JUDGE0_API_KEY
python scripts/qpg95_canary_campaign.py status  --db $DB --run-dir "$RUN"   # no network
```

**Built-in protection:**
- **The database must be local.** The script refuses `neondb`, any `neon.tech` host, any non-loopback host, and any database it did not create.
- **Both authorisations are required:** `--owner-authorized-campaign "QP-G95 canary 298"` and `SPARKLM_CANARY_LIVE=1`. Either one alone is refused before anything is sent.
- **Network is restricted.** Only the configured Judge0 host is reachable during `execute`.
- **Caps.** Each command is capped at 40, 28 and 70 submissions respectively. A campaign ceiling of 298 counts every ledger run, and unfinished runs count at their full budget.
- **No blind resend.** A lost answer is a SAFE STOP. The script prints the exact `--resume RUN_ID` command and never starts a second run on its own. Reconcile or abandon only through the script's `decide` subcommand, with `--confirm`.
- **New authorisation after abandonment.** Abandoning a run and starting again needs a **new** authorisation from you.

**Stop and send me the `status` output if:**
- any stage says INCOMPLETE twice;
- an outcome is UNKNOWN;
- the runtime does not match: Python 3.11.2, Node 12.14.0, OpenJDK 13.0.1, GCC 9.2.0;
- the spend shown exceeds the plan.

## Step 3 — Name three reviewers (GR-153)

The technical reviewer, educational reviewer and approver must be **three different staff accounts** for every canonical question. Name them before the first production canonical approval.

## Step 4 — Production steps (each needs its own "yes", in this order)

1. **Neon branch rehearsal** of migrations up to **0068**: lock timings, triggers, and the 0067 function owner.
2. **Roles and grants** from `docs/PRODUCTION_ROLES_AND_GRANTS.md` §4, applied on the branch first, then production. Include, **right after 0068**: `REVOKE ALL ON groups_judge0ledgerrun FROM learnlm_census_ro; REVOKE ALL ON groups_judge0ledgerevent FROM learnlm_census_ro;` (GR-183: otherwise the census role can read Judge0 tokens).
3. **Per-person operator logins**, following `docs/OPERATOR_IDENTITY.md` §4 and §7. The operator alias variables go on **operator machines only, never on Render** (GR-185). Verify on the Neon **direct** endpoint that `-c role=` works (not yet verified).
4. **Release-branch push/merge.** Render auto-deploys **and auto-migrates**, so take a Neon PITR point first. This needs step 2a to have passed.
5. **Read-only census** (GR-97).
6. **Legacy approval cutover** (`docs/LEGACY_APPROVAL_CUTOVER.md`).
7. **Operator identity switch-on** (GR-106/134).
8. **Canonical activation in production**: only after a language is Judge0-certified **on production evidence** and a question has its three-person approval.
9. **`SPARKLM_CANONICAL_SERVING`** stays OFF until you decide D6.

## Step 5 — Decisions raised in QP-G95 (no rush; none blocks the canary)

| # | Decision | Recommendation |
|---|---|---|
| 5a | Questions with a hand-written wrapper (3–5 in earlier snapshots) are now blocked for learners **in that language** (GR-160/187) | Keep blocked; move them to generated or canonical harnesses later |
| 5b | Production Elo is scaled by Judge0 run time and memory (GR-190) | Fix in the learner-model milestone, not now (it changes learner-facing ratings) |
| 5c | Canonical submissions are never learner-model evidence today (GR-192) | Decide with the adaptive-learning proposal |
| 5d | Consent framework before any learner study (GR-164) | Required before stage R2 |

## Not needed from you

- No new Judge0 key and no plan change. A negative "remaining" is normal; only HTTP 429 means exhausted.
- No Gemini rotation (done).
- No decisions on the QP-G95 engineering findings: they were fixed or documented locally.
