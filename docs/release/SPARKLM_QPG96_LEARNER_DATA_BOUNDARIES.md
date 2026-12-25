# SparkLM QP-G96: learner-data boundaries (GR-190, GR-192, GR-193, GR-194)

Date: 2026-12-24. Branch `qp/g96-real-certification-release` (base `2189221`). Not committed, not pushed, not deployed.

Evidence labels: TESTED LOCALLY · MOCKED · LIVE JUDGE0 · NEON BRANCH · PRODUCTION · DOCUMENTED ONLY · OWNER APPROVAL REQUIRED · NOT RUN

## Owner instruction (QP-G96)

> Separate production Elo from Judge0 runtime and memory measurements. Do not treat canonical submissions as learner-model evidence unless the event pipeline supports it. Do not represent the existing 19 LeetCode tags as validated Knowledge Components. Do not make learning-gain claims.

This instruction settles open decision OD-E9 in the QP-G95 adaptive-learning proposal: the multipliers do not stay in production.

## 1. What changed

### 1.1 GR-190: production Elo no longer reads runtime or memory (TESTED LOCALLY)

**Before.** `EloEngine.calculate_new_rating` multiplied a correct answer's gain by two factors taken from the **first** hidden case's Judge0 reading:

- time: x1.5 under 60 ms, x0.5 over 250 ms;
- memory: x1.2 under 30,000 KB, x0.8 over 55,000 KB.

`ProgressionService.apply_submission` passed both numbers in. The same knowledge could therefore earn anything from 0.4x to 1.8x the gain, depending on runtime, language, input size of case 1 and provider queue load. `kt_features` had already ruled `execution_time_ms` "EXCLUDE — UNSAFE AS A PROXY".

**After.**

| File | Change |
|---|---|
| `backend/LearnLM/groups/engines/elo_engine.py` | The update uses correctness and the expected score (rating vs difficulty) only. `execution_time_ms` and `memory_used_kb` stay in the signature with default `None` for backward compatibility, but they are explicitly discarded. The three runtime-based insight strings ("Blazing fast", "Correct, but slow … O(n²)", "heavy memory usage") are gone. The insight for a correct answer is now "✅ Solution Accepted! All hidden test cases passed." The [0, 50] gain clamp is unchanged; with K = 32 a gain can no longer exceed 32. |
| `backend/LearnLM/groups/services.py` (Elo call site in `apply_submission` only) | The call no longer passes `execution_time_ms` or `memory_used_kb`. `exec_time` and `mem_used` are still written to `CodeSubmission.execution_time_ms` / `memory_used_kb`, as provenance. |

**Callers of `calculate_new_rating` (grep of all `.py`).**

| Caller | Before | After |
|---|---|---|
| `groups/services.py` `apply_submission` | passed first-case time and memory | correctness and difficulty only |
| `groups/hybrid_router.py` `route_recommendation` | positional, no runtime (multipliers were already 1.0) | unchanged, identical output |
| management commands, agent tools | none call it | none |

`calculate_decay.py` uses `apply_time_decay`, which is unchanged.

**Behaviour change for learners** (takes effect only after an authorised deploy; NOT RUN in production):

- A correct, rated answer now gains exactly `32 x (1 - expected)`. Previously the gain was between 0.4x and 1.8x that amount, depending on the first case's timing and memory.
- The old combined multiplier (time x memory) ranged from 0.4 to 1.8. Where it was above 1, the learner now gains less; where it was below 1, the learner now gains more:
  - a first case under 60 ms always had a multiplier of 1.2 to 1.8;
  - a first case over 250 ms always had a multiplier of 0.4 to 0.6;
  - between those, memory alone gave 0.8, 1.0 or 1.2.
- Which languages fall in which band was never measured on live Judge0, so no per-language claim is made.
- Wrong answers, practice mode, non-evidence verdicts, repeat solves and canonical submissions are unchanged.
- Existing ratings are not recomputed. Ratings earned under the old rule keep their runtime component. Replaying history would need an owner decision and a data migration; neither is proposed here.
- The response shape (`elo_update` with old_rating, new_rating, rating_change and insight) is unchanged. Only the insight text for a correct answer differs.

**Tests.** New file `backend/LearnLM/groups/test_qpg96_elo_runtime_independence.py` has 17 tests:

- an engine grid of 9 times x 9 memory values, including `None`, x 4 rating/difficulty pairs x correct/wrong, all giving an identical result;
- a fast/small versus slow/large pair (exactly +16 each);
- the insight text does not interpret runtime;
- positive controls showing that correctness and expected score still move the delta;
- the clamp;
- signature compatibility;
- `kt_features` still rules execution time UNSAFE;
- a static AST guard that the `services.py` call passes exactly three arguments and no runtime keywords;
- a service-level pair of identical submissions that differ only in Judge0 time and memory, for both correct and wrong answers. They give identical deltas, ratings and insights, and the time and memory are still stored.

RED before the fix: 8 failed, 9 passed. GREEN after the fix: 17 passed (TESTED LOCALLY).

**Existing tests changed: none.** No existing test pinned the multipliers. Tests that assert `rating_change > 0`, `< 0` or `== 0.0` (coding views, smoke, concurrency, trust boundary, multilingual gate, routing hygiene, shadow) hold under the new rule.

### 1.2 GR-192: canonical submissions are excluded from every learner-model path (TESTED LOCALLY, design unchanged)

S10 (QP-G91) sets `adaptive_eligible = False` in `apply_submission` whenever `canonical is not None`. Existing tests asserted only the flag: on the agent path with a trusted question, and on the view path with a question that was not otherwise eligible. That means the override's consequences were never isolated.

New file `backend/LearnLM/groups/test_qpg96_elo_canonical_exclusion.py` has 6 tests. Each uses an ORACLE_VERIFIED Python question, so the S10 override is the only difference from the control. A canonical submission:

| Path | Canonical submission | Positive control (`canonical=None`) |
|---|---|---|
| Elo (`profile.elo_rating`, `rating_change`) | unchanged, 0.0 | moves |
| SM-2 / HLR half-life, topic accuracy, reviews, `last_practiced` | unchanged | moves |
| SM-2 recall-quality look-back | two canonical wrong answers do not lower a later solve's half-life | n/a |
| `RecommendationLog` outcome closure (router training label) | stays open | closed with the outcome |
| Routing telemetry (`compute_routing_telemetry`) | n = 0 | n = 1 |
| XAI tensor (`TensorBuilder`) time/space | cold-start 0.5/0.5 | measured |
| Glicko-2 shadow (`LearnerTopicSkill`) | no row | row written |
| `recompute_mastery` (second writer of accuracy) | ignored | counted |
| IRT `irt_latent_*` | no submission writer exists; only onboarding writes it | n/a |

The positive control is exactly the behaviour of the mutant that deletes the S10 override, so each assertion is shown to be able to fail. Result: 6 passed (TESTED LOCALLY).

Profile counters (`total_submissions` and `successful_submissions`) still count canonical attempts. They are activity counters, not learner-model estimators.

### 1.3 GR-193 / GR-194: wording (DOCUMENTED ONLY)

A grep of backend code, admin, management commands and docs found no string that calls the topic tags validated knowledge components, and none that claims a learning gain. The research plans already mark such claims **NOT PERMITTED** (QP-G94 plan C9, C13–C15). Wording corrected:

| Location | Was | Now |
|---|---|---|
| `groups/kt_features.py` `topic_id` | "The concept axis." | The only concept axis available, explicitly **not** validated KCs (single-assignment LeetCode-style tags, no Q-matrix, no CS1 KCs, no per-language realization) |
| `kt_dataset/adapters.py` `has_concepts` comment | `# Question.topic` | `# Question.topic: topic tags, NOT validated KCs (GR-193)` |
| `groups/kt_features.py` `execution_time_ms` | UNSAFE ruling | also states that production Elo no longer reads it |
| `README.md` intro, design principle 2, feature table, status table, §2 Elo | "Elo weighted by runtime/memory efficiency", multiplier table | correctness-only Elo; multipliers recorded as removed (GR-190) |
| `README.md` §6 onboarding | claimed onboarding "calibrates a starting rating" and that every submission "nudges" IRT latents | the self-report is stored in `irt_latent_*`, read by nothing, does not change Elo, and its rows are ineligible; per-outcome latent updates are labelled "not implemented (design only)" |
| `groups/kt_features.py` `partial_credit`; `groups/hybrid_router.py` telemetry docstring | "per-case results are not persisted" (E-F11) | `case_results` has persisted per-case outcomes since D-core Phase 1; no learner model reads them |

## 2. GR-194 sub-items

| Item | Finding | Status |
|---|---|---|
| E-F2 | Elo never updates item difficulty (one-sided) | **Open** (QP-G97 model ladder). Now stated in README §2. |
| E-F4 | Onboarding self-reports are stored as `accepted` CodeSubmission rows | **Open** (needs an event-type discriminator, QP-G97). Verified: the rows are `adaptive_eligible=False`, so every estimator excludes them. README corrected. The API message "Onboarding complete! IRT Theta calibrated to X" (`coding_views.py` `CodingOnboardingView`) still overstates a self-report. It was not changed because it is outside this agent's files and its text is user-visible. **OWNER APPROVAL REQUIRED** for the wording. |
| E-F5 | Runs, render-to-submit time and abandonment are not recorded | **Open** (QP-G97 event pipeline; frontend timer) |
| E-F6 | `submitted_at` is grading-completion time | **Open** (QP-G97 `received_at`) |
| E-F7 | No database append-only guard on `groups_codesubmission` | **Open** (needs a migration). **OWNER APPROVAL REQUIRED**. |
| E-F8 | Eligibility is a single boolean with no reason | **Open** (QP-G97) |
| E-F11 | Doc drift on per-case results | **Resolved (wording)**, this phase |
| E-F12 | `CodeSubmission.user` is CASCADE | **Open** (governance decision). **OWNER APPROVAL REQUIRED**. |
| E-F13 | The coach's failure count includes technical failures and ineligible attempts; hints are not linked to attempts | **Open** (`ProgressionService.coach_hint` is outside this agent's lines; QP-G97) |

## 3. Still open (not done here)

1. **L-F1 (new, Minor).** `TensorBuilder` and `coding_views._compute_xai` show learners "Time Complexity" and "Space Complexity" radar scores, plus a coaching tip, computed from the mean Judge0 time and memory of their last 5 eligible accepted submissions. This does not move Elo, mastery or selection, but it presents runtime as a learner attribute, which is the same confound as GR-190, shown on screen. Fixing it changes a frontend contract (`shap_values`). Proposed for QP-G97. **OWNER APPROVAL REQUIRED**.
2. **Historical ratings** keep the old runtime component. A replay needs an owner decision.
3. **Derived eligibility for canonical items** (OD-E8 / E-F9) is unchanged: canonical attempts stay practice-only until the learner-event pipeline (QP-G97) and an owner decision support them.
4. **KC taxonomy (GR-193)** stays open. It needs expert tagging and reliability measurement, as in the QP-G95 proposal. Wording now avoids presenting the 19 tags as KCs.
5. **Learning-gain claims.** None are made. Any such claim stays NOT PERMITTED until the pre-registered studies in the QP-G94 research plan exist.
6. `docs/SparkLM_SRS_v2.docx` (binary) may still describe the multipliers. It was not edited.

## 4. Test evidence

New files are intent-added (`git add -N`). Line endings: CRLF, no BOM.

Affected suites: Elo, grading service, adaptive, router, HLR/mastery, shadow, KT, agent and verdict tests (30 files; the list is in the Agent L report).

| Server | Result | Label |
|---|---|---|
| PG 15 (5432, db `test_learnlm_g96_l15`) | 1,119 passed, 0 failed (6 min 46 s) | TESTED LOCALLY |
| exact PG 17.11 (5434, `postgres:17.11`, db `test_learnlm_g96_l17`) | 1,119 passed, 0 failed (6 min 43 s) | TESTED LOCALLY |

The 1,119 tests include the 23 new tests (17 for GR-190, 6 for GR-192) and the writer-guard suite (`test_question_writer_guard.py`).

This is a targeted run, not the full suite. The full-suite run belongs to the lead's integration gate (NOT RUN by this agent).

No Judge0, Neon, production, Render or flag action was taken. Every Judge0 result in these tests is MOCKED or produced by the local stand-in runner.
