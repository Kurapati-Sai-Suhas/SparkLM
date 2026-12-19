# QP-G95 Agent D report (independent auditor): Phase 1 COMPLETE

Worktree: `wt-qpg95` (base 53f1c6f). Agent D created ONE file: `backend/LearnLM/groups/test_qpg95_gr154_race.py` (CRLF, no BOM, untracked; the lead may `git add` it). No doc edits and no production-code edits. No network, no manage.py, no `.env` reads, no git writes. DBs used: `test_learnlm_g95_d15`, `_d15m` (RED probes; the M2 probe dropped the 0065 trigger IN THAT TEST DB ONLY, and `--create-db` rebuilds it), `_d5432`, `_d5433`, `_d1711`.

Note: the tests ran against the worktree while Agents A/B/C were editing it (for example, A's `educational_review_record` gate change was present). They need a re-run on the integrated tree in Phase 2.

## Status
| Task | Status |
|---|---|
| 1 GR-154 two-connection race test | **DONE.** 5 race tests pass on PG 15.4, exact 17.11 and 17.12. RED proven with 3 mutants. No unsafe state found. One defence-in-depth Nit (D-01). |
| 2 GR-158 metadata GET count | **DONE.** `runtime_identity --check` = **7**; certify/Oracle/gate = **3** each [CODE+TEST]. New finding D-02: the check can pass vacuously (strict xfail). |
| 3 PRODUCTION_ROLES_AND_GRANTS stale text | **DONE** (list below; Agent A edits) |
| 4 Research-plan Gemini wording | **DONE** (exact replacements below) |
| 5 Contradictions / blockers | **DONE** (C-1..C-9, D-01..D-04) |

---

## 1. GR-154: canonical promotion/publication vs educational REJECT

### Locking model [CODE]
- **Trigger.** 0065 (`migrations/0065_phase5_certification_guards.py:128-140`) BEFORE INSERT on `groups_educationalreview`: `pg_advisory_xact_lock(47033, NEW.version_id)`. It locks the reviewed version ONLY.
- **Act-side lock.** `authoring_evidence.lock_version_for_educational_review` (`authoring_evidence.py:590-603`) locks the version and every same-content sibling, in ascending order.
- **Promotion.** `question_promote` (`question_promote.py:136-176`) takes FOR UPDATE on the question row and the approval row. Then `_canonical_recheck` (`:418-444`) takes 47033 and re-derives the whole chain: `canonical_approval_evidence_problems` → `approval_version_problems` → `educational_problems`, with `require_accept`.
- **Publication.** `question_status._apply` (`:343-382`) takes FOR UPDATE on the question, then `current_for`, then 47033 on that approval's version, then `_publication_blockers`. Its canonical branch (`:279-292`) re-derives the same chain.
  - The approval is read before the lock (`:371`). If a newer approval lands in between, publication judges an unpromoted approval and fails closed.
- **Recording.** `educational_review_record` (`:105-124`) locks explicitly only for an ACCEPT. A REJECT or REVISE relies on the trigger alone.

### Test `groups/test_qpg95_gr154_race.py` [TEST]
Every act runs through its real command on its own connection: a thread each, `django_db(transaction=True)`. The configured runtime is FakeJudge0, a test double with a `requests` tripwire. Each wait is read from `pg_locks`: one backend holds advisory lock (classid 47033, objid = version id, objsubid 2) and another backend waits on that exact key.

| Test | Order | Observed wait | Outcome asserted |
|---|---|---|---|
| a | promotion holds, then REJECT | advisory (47033, V), REJECT waiting | Promotion commits ORACLE_VERIFIED. The REJECT finishes after it and prints "does NOT withdraw". Publication then refuses ("decided REJECT") with the database unchanged. Canonical eligibility is withdrawn. |
| b | REJECT holds (inserted, uncommitted), then promotion | advisory (47033, V), promotion waiting under its row lock | Promotion refuses ("decided REJECT … Nothing written"). Trust stays UNVERIFIED. The only state change is the REJECT row. |
| c1 | publication holds, then REJECT | advisory, REJECT waiting | The question is PUBLISHED. The REJECT lands after it and says "already PUBLISHED … does NOT withdraw". Canonical eligibility is withdrawn. The legacy `is_adaptive_eligible` stays True: pinned as GR-137, an owner decision. |
| c2 | REJECT holds, then publication | advisory, publication waiting | Publication refuses with nothing written. Status stays PENDING_REVIEW. |
| d | promotion holds, then a same-content sibling version (A→B→A via `version_record_canonical`) | `transactionid` ShareLock at COMMIT: the deferred FK check waits on the question row's FOR UPDATE | The sibling commits only after promotion. A REJECT of the sibling then blocks publication ("(identical content)"). |

Plus two GR-158 tests (section 2).

**Results** (fresh DB each time; `server_version` captured by the test):
- PG 15.4 (:5432): race file 6/6 pass (×3 runs); full file **7 passed, 1 xfailed**.
- Exact PG 17.11 (:5434, `17.11 (Debian 17.11-1.pgdg13+2)`): **7 passed, 1 xfailed**.
- PG 17.12 (:5433): race tests 6/6 pass.

**RED evidence.** Each mutant is a pytest plugin in `scratchpad/g95/d_mutants/`, loaded with `-p`; no source was edited.

| Mutant | Effect | Result |
|---|---|---|
| M1: `lock_version_for_educational_review` is a no-op | a, b, c1, c2 FAIL ("NOT serialized"). In b, promotion **succeeded** while the REJECT was in flight: the exact unsafe state the test guards. | killed |
| M2: the 0065 trigger is dropped | a, b, c1, c2 FAIL | killed |
| M3: `select_for_update` is a no-op | d FAILS: the sibling commits under the held promotion | killed |

**Verdict:** I found no path where a promoted or published state rests on a REJECTed version the act could have seen. A REJECT that loses the race is the documented post-act case: GR-137, manual withdrawal. It is seen by the next stage and by canonical eligibility.

### Proposed register text, GR-154 (status column)
> **RESOLVED locally (QP-G95, true two-connection race).** `groups/test_qpg95_gr154_race.py` drives canonical `question_promote --version` and `question_status --to PUBLISHED` against `educational_review_record --decision reject` on separate PostgreSQL connections, in both orders. The waiting connection is observed in pg_locks on advisory lock (47033, version). An act that holds the lock commits, and the REJECT that waited for it blocks the next stage and withdraws canonical eligibility. An act that waits refuses with nothing written. A same-content sibling version cannot be created under a held promotion (FK-at-commit wait on the question row). Passes on PG 15.4, 17.11 and 17.12. RED: a no-op application lock, a dropped 0065 trigger, or no row lock each fail it. Residual: the sibling case relies on the implicit FK wait, not on the REJECT's own lock (D-01). *Before (QP-G94):* lock re-read tests m11/m12 only.

---

## 2. GR-158: exact metadata GET counts [CODE + TEST]
| Command | GETs | Code |
|---|---|---|
| `runtime_identity` (with or without `--check`) | **7**: `/about` + `/config_info` + `/languages/{id}` × 5 (`common/languages.py:103-112`: python 92, java 62, cpp 54, c 50, javascript 63). No POST, no poll, no retry. If `/about` or `/config_info` fails, the command stops after 1 or 2. | `runtime_identity.py:77-78, 90-92`; `execution_provider.py:231-253` (one `_http.get` per call, no retry) |
| `certify_language --runner judge0` (one language per run) | **3** | `certify_language.py:231` → `judge0_certification.py:397-422` (`observe`); `METADATA_REQUESTS = 3` (`:119`) |
| `oracle_execute` / `quality_gate --runner judge0` (GR-147 re-observation) | **3** each | `oracle_execute.py:312`, `quality_gate.py:355` → `reobserve` (`judge0_certification.py:842-872`) |
| `--plan-only` | 0 | existing test `test_plan_only_prints_the_exact_plan_and_makes_no_request` |

`test_gr158_metadata_gets_per_command` measures each of these on FakeJudge0 (7 / 3 / 3 / 3) [TEST]. The campaign total in JUDGE0_RUNNER.md, 21 (+7 optional), is consistent: 15 + 3 + 3.

**So:** the owner checklist B2 and preflight §2 (7) are correct. The register GR-158 ("3 metadata GETs") is wrong.

**Replacement text, register GR-158 status:**
> **Open (deploy check).** The 2026-10-04 snapshot showed these as provider defaults. Before deploy, with the owner's authorization, run `runtime_identity --check`: 7 metadata GETs (`/about`, `/config_info`, `/languages/{id}` for each of the five languages), no submission, not billed. (`certify_language`, `oracle_execute` and `quality_gate` read 3 each, for one language.) QP-G95 Agent D finding D-02: until its patch lands, `--check` also passes when `/config_info` reports no maxima, so the operator must read the provider maxima explicitly. G-11's second half (provenance 500 after the POST) is fixed locally.

### D-02 (Minor, new): the GR-158 deploy check can pass vacuously [CODE + TEST]
`runtime_identity.py:83-89` only adds a problem when `max_<name>` is numeric and smaller than the value sent. If `/config_info` omits `max_cpu_time_limit` or `max_memory_limit` (or returns a non-number), there is no problem and `--check` exits 0. The command never prints the maxima (`:115-126`), and the `--json` payload does not include them either. The preflight GO rule, "no line reads exceeds…", is therefore satisfied without verifying anything.

The certification runner refuses this same case: `judge0_certification.identity_problems`, `_LIMIT_MAXIMA` (`:97-100`), "does not report", tested at `test_qpg91_judge0_runner.py:501`.

Pinned by `test_gr158_the_limits_check_fails_closed_without_provider_maxima`: `xfail(strict=True, raises=AssertionError)`. It turns XPASS, and so fails, once the patch lands; then remove the marker.

**Patch for the lead** (`groups/management/commands/runtime_identity.py`, owned by nobody), replacing lines 83-89:
```python
        for name, value in limits_sent.items():
            maximum = config_info.get("max_" + name)
            if not isinstance(maximum, (int, float)) or \
                    isinstance(maximum, bool):
                problems.append(
                    f"the provider does not report a numeric max_{name} "
                    f"({maximum!r}); whether it accepts {name}={value} is "
                    f"UNVERIFIED (GR-158)")
            elif value > maximum:
                problems.append(f"{name}={value} exceeds the provider's "
                                f"max_{name}={maximum}: every submission "
                                f"would be rejected")
```
Then, after the `result mode` line (`:120`), add:
```python
        write(f"  limits sent     {limits_sent}")
        write(f"  provider max    cpu={config_info.get('max_cpu_time_limit')!r} "
              f"memory={config_info.get('max_memory_limit')!r}")
```
`--record` keeps refusing only on "exceeds" (`:147`), so recording behaviour does not change; `--check` now fails closed.

**Preflight §2 GO line, replacement:**
> **GO if** the command exits 0, the `provider max` line shows `max_cpu_time_limit` ≥ 5.0 and `max_memory_limit` ≥ 256000, no line reads `exceeds` or `does not report`, and each language shows its pinned runtime (Python 3.11.2, Node 12.14.0, OpenJDK 13.0.1, GCC 9.2.0 ×2). **NO-GO otherwise**: every learner submission could be rejected after deploy.

(Until the patch lands: "…and the operator has confirmed both maxima in the provider's `/config_info` response.")

---

## 3. `docs/PRODUCTION_ROLES_AND_GRANTS.md`: stale text (Agent A edits) [CODE]
State at base 53f1c6f:
- **P1 is applied:** `question_versions.py:256, :388` use `created_by_id=`. The D-F1 `KNOWN_BLOCKER` (`test_qpg94_grants_canonical.py:424-428`) can no longer fire.
- **P2 is applied:** `certify_language.gate_canonical_probe`, `oracle_execute` "COMPLETE canonical grant list", and `quality_gate.py:158-159` all use `CANONICAL_COMMAND_PROBES`. So `probe_gated()` is True and `test_a_billed_command_refuses_a_missing_grant_before_any_provider_call` passes instead of xfailing.
- **D-F4 is fixed:** `MISLABELLED = {}` (`:434-438`).
- **In QP-G95, Agent A replaces the blanket refusals with gates** (GR-155): `gate_canonical_writer` in the working tree.

Stale lines:
1. **L284** "The three XFAILs are gone." D-F1's xfail is gone as well. Write "All four QP-G94 XFAILs (D-F1, and D-F2 ×3) are gone."
2. **L287** "P3 and P4 remain open (GR-155, GR-156)." After QP-G95 A and B this becomes "P3 applied (GR-155, QP-G95), P4 applied (GR-156, QP-G95)", or whatever they finally land.
3. **§7 table, L289-296.** P1, P2, D-F4 and P5 are listed as "still needed" but are applied. Their text is present tense:
   - "Today a missing SELECT is found only after Judge0 submissions are billed…";
   - "XFAILs until this is wired";
   - "(XFAIL naming D-F1)".
   
   Move them under a "Resolved in QP-G94" heading or mark each row "applied". The P3 row ("still **refuse production outright** … asserts that the blanket refusal is still in place") is stale once A's gates land. `test_an_ungated_writer_is_still_refused_on_production` then SKIPs per writer (`production_gated`).
4. **§8 L302-304** "70 passed, 4 xfailed" / "61 passed, 4 xfailed" / "50 passed, 4 xfailed". These are pre-P1/P2 counts. Expected now: 0 xfailed from these files. The pass counts must be re-measured on the QP-G95 tree; I did not run the grants suite because A is changing it.
5. **L306**, the whole paragraph "The 4 XFAILs are the open findings…". Replace with "No XFAIL remains in the grants files: D-F1 (P1) and D-F2 (P2) are applied."
6. **L308** "(Judge0 ledger rows excepted under D-F2)". Since P2, a drop is refused before any provider call, so there is no exception. Delete the parenthesis.
7. **Single-drop table, L312-318:**
   - "version_record_canonical (P1 emulated)": P1 is real now. `test_version_list_with_patch_p1_emulated` is redundant and could be removed.
   - "0 (no gate yet, P3)" for `version_record_canonical`, `certify_language` and `educational_review_record`: stale after A's gates. Re-measure the gate-vs-server split.
   - "(9 of them after billing, D-F2)", "(2 after billing, D-F2)", "(2 after billing, D-F2; 1 mislabelled, D-F4)": stale. P2 puts every grant drop in the gate before billing, and D-F4 is fixed. Re-measure.
8. **L325** "Once P2/P3 wire `CANONICAL_COMMAND_PROBES` into each gate…" is now fact. Restate it as the measured result.
9. **L1/L3** "PREPARED, NOT APPLIED": still true for production. OK.

---

## 4. Research plan: Gemini wording (exact replacements)
There are two copies, with line numbers offset by 2:
- `reports/qpg94/SPARKLM_QPG94_RESEARCH_VALIDATION_PLAN.md` (R)
- `wt-qpg95/docs/release/SPARKLM_QPG94_RESEARCH_VALIDATION_PLAN.md` (W)

Historical wording: dated 2026-12-12; inputs are `register_final.md` (QP-G93, where GR-143 = "Rotation is unconfirmed … open").

| R / W line | Old | New |
|---|---|---|
| 242 / 240 | `**Gemini must not be used for fault generation until GR-143 (leaked key) is resolved** [REGISTER].` | `**Gemini must not be used for fault generation until GR-143 (exposed key) is closed** [REGISTER]: rotation was owner-confirmed complete on 2026-12-12; deletion of the old key in the provider console and the Render update still await owner confirmation.` |
| 540 / 538 | `a live Gemini key in public git history (GR-143, open).` | `a Gemini key exposed in public git history (GR-143: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation; the history is kept as an audit record).` |
| 557 / 555 | `No research data to n8n, Gemini or Sentry until GR-16/59/76/143 are resolved and disclosed` | `No research data to n8n, Gemini or Sentry until GR-16/59/76 are resolved and disclosed and GR-143 is closed (rotation owner-confirmed 2026-12-12; old-key deletion and Render update await owner confirmation)` |
| 599 / 597 | `(not Gemini until GR-143 is resolved)` | `(not Gemini until GR-143 is closed: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation)` |
| 643 / 641 | `until GR-16, GR-59, GR-76 and GR-143 are resolved;` | `until GR-16, GR-59 and GR-76 are resolved and GR-143 is closed (rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation);` |

Optionally, under the header (R:5 / W:3), add:
> **Status note (QP-G95, 2026-12-18):** GR-143 references updated: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.

---

## 5. Contradictions and blockers

### Contradictions (file:line → fix)
- **C-1. GR-158 GET count.** `register_qpg94.md:162` says "3 metadata GETs". The checklist (`:56`), preflight (`:45`) and JUDGE0_RUNNER (`:225`) say 7. The code says 7 (section 2). Fix: the GR-158 text in section 2.
- **C-2. Review finding count.** `SPARKLM_QPG94_ACTIVATION_AND_CERTIFICATION_READINESS_REPORT.md:30` (also the docs/release copy) says "All ten findings were handled: nine fixed …; one accepted". E_review has **eleven** (G-01..G-11), and §6 of the same report lists 11. Replacement:
  > The independent review found no blocker. All eleven findings were handled: nine fixed, each with a test that fails on the reviewed code and passes on the fix; one accepted and documented (G-09); one partly fixed, with the provider-limits check left as an owner action (G-11, GR-158).
- **C-3. XFAIL counts in the grants doc.** PRODUCTION_ROLES_AND_GRANTS §7 (L284, "three XFAILs are gone") contradicts §8 (L302-306, "4 xfailed … open findings"). The test evidence index (`:35`) says D-F2's xfails are gone but does not mention D-F1. Fix: section 3, items 1, 4, 5.
- **C-4. GR-143 issue column.** `register_qpg94.md:147` still reads "Rotation is unconfirmed", while the status column says ROTATION COMPLETED (owner confirmed 2026-12-12). Replace the issue text with "A live Gemini API key was exposed in the public Git history (security)."
- **C-5. Research plan says GR-143 is open.** It still treats GR-143 as open or unresolved (section 4), unlike the register, checklist A1, preflight `:29` and readiness §11.
- **C-6. QP-G93 release docs in `wt-qpg95/docs/release/` still say "rotate".** These are `SPARKLM_OWNER_ACTION_CHECKLIST.md:11`, `SPARKLM_PRODUCTION_DEPLOYMENT_RUNBOOK.md:11, :95`, and `SPARKLM_QPG93_RELEASE_READINESS_REPORT.md:13, :42, :63, :84`. The runbook also still has leaf 0066.
  - The preflight (`:20`) says it replaces runbook §0.3/§2.5/§3/§8/§9 and the leaf, but runbook step 1 and checklist item 95 are outside those sections.
  - Runbook L11 replacement:
    > 1. Gemini (GR-143): rotation owner-confirmed complete 2026-12-12. Before deploying anything that depends on Gemini, the owner confirms the old key is deleted in the provider console and Render holds the new key. Do not rotate again.
  - Runbook L95 replacement:
    > - [ ] Gemini: old key deleted and Render key updated (owner confirmation; rotation done 2026-12-12)
  - For the historical QP-G93 readiness report and owner checklist, add a top banner:
    > Superseded for GR-143 by QP-G94: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.
- **C-7. Reverse-guard list.** `SPARKLM_QPG94_PRODUCTION_PREFLIGHT.md:71` lists reverse guards "(0059, 0061, 0062, 0065, 0066, 0068)" and omits **0056**, which has one (`0056_qpg88_evidence_guards.py:42-49, :216`). Replace with "(0056, 0059, 0061, 0062, 0065, 0066, 0068)". 0067 has none, which is correct (function only).
- **C-8. Migration leaf.** All QP-G94 docs say leaf `0068_qpg94_judge0_ledger`: preflight `:58`, `:102`; readiness `:141`; checklist `:79`; LEGACY_APPROVAL_CUTOVER `:17` ("0055–0068"); test evidence index `:90`. If Agent C lands `0069_qpg95_*`, every one of these must say 0069, and 0069 needs its own reverse-guard decision.
- **C-9. GR-154 status.** `register_qpg94.md:158` says "A true two-connection canonical race test is still absent". It now exists: use the GR-154 text in section 1.

**Consistent (checked):**
- Budgets agree across register GR-11, JUDGE0_RUNNER `:219-230`, checklist `:41-55`, readiness `:107-114` and preflight `:75-81`: 220 / 269 / 298, $0.37 / $0.46 / $0.51, metadata 21 (+7), polls 220..5,380.
- The 180 in register GR-11 is the QP-G93 "Before" figure.
- Flags: `docs/FEATURE_FLAGS.md` documents `SPARKLM_CANONICAL_SERVING`, `SPARKLM_ELIGIBILITY_CACHE_TTL` and `SPARKLM_OPERATOR_IDENTITY` as off, matching preflight §1.4.

### Code findings (severity-ranked; none blocks release)
- **D-02 (Minor).** The GR-158 check passes vacuously (section 2; patch given).
- **D-01 (Nit, defence in depth).** A REJECT/REVISE locks only (47033, its own version), via the trigger. Promotion and publication lock the version plus its siblings. A REJECT on a sibling created after the act computed its lock set would not wait. Today that is impossible only because the new QuestionVersion's deferred FK check waits on the act's FOR UPDATE of the question row (test d, mutant M3). That safety is implicit. Patch for `educational_review_record.py` (owner: Agent A; or the lead), replacing `:105-118`:
  ```python
          with transaction.atomic(using=alias):
              # GR-154 (QP-G95, Agent D D-01): EVERY decision takes 47033 on
              # the version AND its identical-content siblings, ascending —
              # the set promotion/publication lock — not only the 0065
              # trigger's single version.
              authoring_evidence.lock_version_for_educational_review(
                  version.pk, using=alias)
              if decision == EducationalReview.DECISION_ACCEPT:
                  late = authoring_evidence.\
                      educational_review_separation_problems(
                          version.pk, reviewer.pk, using=alias)
                  if late:
                      raise CommandError("refusing:\n  • "
                                         + "\n  • ".join(late))
  ```
  - **Deadlock-free:** every holder takes ascending ids, and the trigger re-lock is re-entrant.
  - **Grants:** the role already SELECTs `groups_questionversion` (`same_content_version_ids` is used at `:88`).
- **D-03 (Nit).** `version_record_canonical.py:69-72` refuses an ORACLE_VERIFIED question in an unlocked pre-check only, and its message says "as a legacy question" even for a canonical question.
  - Test d shows a version recorded on a question that became ORACLE_VERIFIED during the command. That version is not activated, so trust is unaffected.
  - A promoted canonical question cannot get a new canonical version without demotion, and the message misleads.
  - Fix, if wanted: word the message by origin. Optionally re-check `trust_state` inside `record_canonical` after `SET CONSTRAINTS ALL IMMEDIATE` (so the FK wait happens before the re-read).
- **D-04 (info; GR-137, an owner decision).** After a post-publication REJECT, `Question.is_adaptive_eligible` (legacy, PUBLISHED and ORACLE_VERIFIED) stays True until a manual demotion. Canonical eligibility is withdrawn at once. This is now pinned in test c1, so any change to it is a visible decision.

## Files changed
- NEW `backend/LearnLM/groups/test_qpg95_gr154_race.py`:
  - 5 two-connection race tests (a, b, c1, c2, d);
  - `test_gr158_metadata_gets_per_command`;
  - `test_gr158_the_limits_check_fails_closed_without_provider_maxima` (strict xfail, D-02);
  - `test_zz_print_observed`.
- Scratch only: `scratchpad/g95/d_mutants/d_mutant_m{1,2,3}.py` (RED plugins).

## Residual risks
- The race tests cover the canonical path on local PostgreSQL. Neon is not exercised: the pooler and lock timing are unverified (GR-134).
- D-01 is open until its patch lands.
- These results come from a tree in flux. Re-run on the integrated tree in Phase 2.

**Phase 1 complete.**
