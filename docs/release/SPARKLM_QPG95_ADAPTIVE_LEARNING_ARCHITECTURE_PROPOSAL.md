# SparkLM QP-G95 — Agent E: Adaptive-Learning Architecture Proposal

**Date:** 2026-12-18. **Role:** Agent E (research methodologist + ML infrastructure / data-pipeline architect).
**Status:** DESIGN PROPOSAL ONLY. Nothing here is implemented, and nothing here is a result. No code, migration, test or repository file was edited. No network call was made, `manage.py` was not run, and no `.env` file or secret was read. Every repository fact was read from the worktree `wt-qpg95` (base `53f1c6f`).
**Authorization:** Every implementation step named here needs its own owner authorization. This document authorizes nothing.
**Write status:** COMPLETE — sections 0–2, A (event pipeline), B (KC taxonomy), C (model ladder), D (policy preparation), E (governance R0–R5), F (milestones), G (risks), H (register candidates), I (IEEE reviewer attack).

### Labels

| Label | Meaning |
|---|---|
| **[CODE]** | A fact read from the repository in this unit, with its file (and line where useful). |
| **[PROPOSAL]** | A design choice made in this document. Not implemented. |
| **[STANDARD METHOD]** | A textbook method named from general knowledge. **Its citation was not re-verified in this unit** (no network). It must be checked against primary sources before publication (GR-25 pattern). |
| **[ASSUMPTION]** | An unverified premise or a made-up planning input. **Every number marked [ASSUMPTION] is for illustration, not a measurement.** |
| **[WORKED EXAMPLE]** | Arithmetic on [ASSUMPTION] inputs. **Not a result.** |
| **[POLICY] / [OWNER]** | A value or decision the owner must make. This document does not make it. |
| **[REGISTER] / [PRIOR REPORT]** | Stated in `reports/qpg94/register_qpg94.md` or `SPARKLM_QPG94_RESEARCH_VALIDATION_PLAN.md` (the "R-plan"). |

---

## 0. Evidence position (read first)

1. **5 learners, 0 eligible learner interactions** (GR-01 [REGISTER]). No learner model, policy, calibration or learning-gain quantity has ever been estimated on SparkLM data.
2. **6 trusted legacy questions**, each verified in exactly one language (GR-02, GR-87 [REGISTER]). **No language is Judge0-certified** for any canonical question.
3. **KC tagging is unvalidated** (GR-13); **forgetting evidence is declarative-memory only** (GR-14); **subgroup calibration is unmeasured** (GR-15); **grader false-accept / false-reject rates are unmeasured** (GR-03, R-plan §5).
4. **No consent or governance framework exists**, and the 5 existing learners were not consented for research (GR-164 [REGISTER]).
5. **No learning gain is claimed anywhere in this document.** No model is claimed to be better than another on SparkLM. The only empirical numbers quoted are (a) register facts and (b) one local research artifact on a public, non-programming dataset (§C.1), labelled as such.

This proposal therefore does one thing: it fixes **what data must exist, in what shape, with what guarantees**, and **how models and policies will be judged**, before any data exist — so nothing is chosen after the data are seen.

---

## 1. EXPLANATION FOR THE PROJECT OWNER — BEGINNER-FRIENDLY

**Terms first.**
- *Learner event:* one thing that happened to one learner, written down once: "was shown question 12 in Java", "submitted code that got Wrong Answer", "received a hint".
- *Knowledge evidence:* an event that honestly tells us something about what the learner knows. A Wrong Answer on a question whose answer key we have checked is evidence. A compile error, a crash, or the grading server failing is **not** evidence about knowledge.
- *Knowledge component (KC):* one small skill, such as "write a loop that runs exactly n times" or "compare strings correctly in Java". A question can need several KCs.
- *Knowledge tracing (KT):* a model that reads a learner's history and predicts "will this learner get the next question right?"
- *Baseline:* the simplest reasonable model. A fancy model is only worth anything if it beats the baseline on learners it has never seen.
- *Calibration:* when the model says "70% chance", about 70% of those cases should succeed.
- *Leakage:* a test that accidentally lets the model see the future (for example, the answer it is being asked to predict). Leakage makes a model look excellent and mean nothing.
- *Propensity:* the probability with which the system chose an item. Without it, nobody can later work out how a different selection rule would have done.
- *Shadow mode:* a new model makes its choices and writes them down, but the learner never sees them.

**The problem before.** SparkLM records submissions and has several learner models (Elo, a half-life memory rule, mastery percentages, a Glicko "shadow" model). But the records were built for running the product, not for research. They do not say which selection rule picked an item and with what probability, which consent the learner gave, which skills an item tests, or whether an event is safe to learn from in a single, explicit field. And there is no data yet: zero eligible interactions.

**What this proposal does, in simple words.** It designs (A) one trustworthy, append-only learner-event record with full provenance and privacy rules; (B) a skill (KC) list for introductory programming in all five languages, with a way to check that two experts tag questions the same way; (C) a fair contest between learner models, from the simplest to a Transformer, with rules decided in advance; (D) the logging needed before any adaptive selection could ever be tested; and (E) the stage gates R0–R5 that say what may happen when.

**How things stand now.** No learner-model or learning claim can be made. The code already does several things right: it refuses to let compile errors and provider failures move ratings, it freezes "was this trusted?" at submission time, and it refuses leaky features. What is missing is mostly *recording*: decision context, consent, skills, and a single research-grade event stream.

**A practical example.** A learner submits Java code that times out. Today the submission is stored as `time_limit` and correctly moves no rating. Under this proposal, the same attempt also becomes one event: `ATTEMPT`, outcome `TIME_LIMIT`, evidence class `TECHNICAL_FAILURE`, with the question version, the Java runtime identity, the certification state at that moment, the selection decision that served it, and the hints already received. A later analyst can then decide, under a rule written down in advance, how to treat timeouts, without guessing what happened.

**What it proves.** Nothing empirical. It fixes the design and the rules.

**What it does not prove.** That any model works for SparkLM learners; that the KC list is valid; that adaptivity helps anyone learn.

**What remains.** Owner decisions (§E.4); the Judge0 certification campaign (the critical path); consent and ethics; then implementation in small authorized steps (§F).

### 1.1 Why start with the data pipeline and baseline KT before any production Transformer

1. **A model can only be as trustworthy as the events it learns from.** If a provider failure, a compile error, or an unchecked answer key is recorded as "the learner got it wrong", every model — simple or deep — learns a false story. Fixing the record first protects every model at once.
2. **There is nothing to train on.** Zero eligible interactions. A Transformer has tens of thousands to millions of parameters; it needs very large numbers of attempts. Simple models (item difficulty, Elo, logistic models with a few parameters per skill) can start giving honest, checkable answers with far less data.
3. **Simple models are how we know whether a complex one helps.** A Transformer that cannot beat "how hard is this question on average" on new learners is not an improvement. Without the baselines, nobody can tell.
4. **The local evidence already says "not obviously better".** On the public ASSISTments 2009 dataset (maths, not programming), the repository's own runs show the Transformer at AUC 0.7454 against DKT at 0.7476 ([CODE] `kt_research/results/assist2009_metrics.csv`). That is one seed on one non-programming dataset; it proves nothing about SparkLM, but it gives no reason to rush.
5. **The policy needs things a Transformer does not give for free:** per-skill mastery, uncertainty, and interpretable reasons. Logistic and Bayesian models give these directly.
6. **Production safety.** The web tier deliberately does not load PyTorch ([CODE] `groups/agent/kt_signal.py` docstring). Putting a deep model on the request path reverses a deliberate decision and adds an operational risk before any benefit is shown.
7. **Order of evidence.** Records first, then baselines, then calibration per language, then (maybe) complex models offline, then shadow mode, then randomized tests. Skipping steps means later claims cannot be defended.

---

## 2. What exists today (code inventory, read-only)

### 2.1 Learner-facing estimators

| Component | What it does | Notes relevant to research |
|---|---|---|
| `EloEngine.calculate_new_rating` ([CODE] `groups/engines/elo_engine.py:33-79`) | Learner-only Elo, K = 32, against `Question.base_difficulty`. | **Item side is never updated** (`base_difficulty` is a static 1000/1300/1600 label, [CODE] `kt_features.py:107-112`). **Gains are multiplied by execution-time and memory factors** (×1.5 / ×0.5 for < 60 ms / > 250 ms; ×1.2 / ×0.8 for memory) and clamped to [0, 50]; losses are not clamped. Execution time is Judge0 runtime, which the repository's own feature inventory marks **UNSAFE as a learner signal** ([CODE] `kt_features.py:92-99`). This is a language/runtime confound inside the production rating. |
| Elo inactivity decay ([CODE] `elo_engine.py:82-120`) | −2 points/day after 7 inactive days, floor 800. | A hand-set forgetting rule; not fitted. |
| `HLREngine` ([CODE] `groups/engines/hlr_engine.py`) | Half-life multipliers ×2.5 / ×1.2 / ×0.3 by SM-2 quality. | **Rule-based, not the fitted half-life regression** of the HLR literature [STANDARD METHOD: half-life regression, Settles & Meeder]. Unvalidated (GR-14). |
| Mastery ([CODE] `hybrid_router.py:43-44`; `services.py:992-995`) | Lifetime running accuracy ≥ 0.8 over ≥ 3 eligible reviews. | Lifetime mean, no recency weighting; topic-level only. |
| Traffic Cop ([CODE] `hybrid_router.py:89-194`) | Routes "hierarchical" vs "flat" from mean accuracy + runs-test z over the last 20 eligible knowledge-evidence attempts; loads `routing_classifier_v2.pkl` if present, else a heuristic. | Window reads knowledge evidence only (GR-83 resolved locally). |
| `HierarchicalEngine` ([CODE] `hybrid_router.py:291-411`) | Next topic = unmastered topic whose prerequisites are mastered, preferring most successors. | Deterministic. |
| `GDCPEngine` ([CODE] `hybrid_router.py:278-288`; `services.py:709-735`) | Descendant penalty propagation. | **Not applied** on the submission path (removed in P2.8b). |
| `IRTEngine` 3PL ([CODE] `hybrid_router.py:264-275`; `services.py:1063-1085`) | Used only as a sanity log at onboarding; `irt_latent_*` written, read by nothing. | Self-report, not measurement. |
| Glicko-2 shadow ([CODE] `groups/shadow.py`, `glicko.py`, `glicko_history.py`; models `LearnerTopicSkill`, `QuestionSkill`, `GlickoSnapshot`) | Two-sided rating on trusted evidence only; **unarmed** (never serves). Snapshots record pre- and post-state per submission; `*_after` is refused as a KT feature. | The best existing template for shadow mode and point-in-time features. Target success 0.7 is labelled a convention, not a measurement ([CODE] `shadow.py:37-41`). |
| Agentic coach ([CODE] `groups/engines/agentic_coach.py`; `services.py:1110-1147`; model `AgenticCoachLog`) | Hint after ≥ 3 consecutive non-accepted attempts on one question (counts **all** statuses, including technical failures). Payload allow-listed (U1). | A hint is an **intervention**; the log is not linked to the attempts it followed or preceded. |

### 2.2 The submission path and its records

| Record | Facts [CODE] | Research relevance |
|---|---|---|
| `CodeSubmission` (`models.py:1169-1281`) | Monthly **range-partitioned** on `submitted_at` (migration 0032). `status` ∈ {accepted, wrong_answer, time_limit, runtime_error, compile_error, memory_limit}. `adaptive_eligible` **frozen at write** (default False). Provenance (D-core Phase 1/3): `provenance_version`, `runtime_identity`, `execution_assurance` (PINNED / MONITORED / UNKNOWN), `execution_attributable`, `question_content_digest`, `harness_digest`, `harness_generator_digest`, `limits`, `case_results` (per case: outcome, provider status, time, memory, **hash** of output, provider token), `question_version` (set only when a recorded version's digest equals what was graded). `user` FK is **CASCADE**. | Closest thing to an event log. Missing: event type, evidence class, decision link, consent scope, request-received time, per-learner sequence number, hint context. `submitted_at` is `auto_now_add` at row creation **after grading** (`services.py:787`), so it is grading-completion time, not submit time. I found **no append-only guard** on this table in the migrations; the only trigger I found on it checks version/question consistency (migration 0058). |
| Evidence rule ([CODE] `execution_status.py` docstring and `_TABLE`; `services.py:389-393, 702-707`) | Exactly one classification table. Only `accepted` / `wrong_answer` are `KNOWLEDGE_EVIDENCE_STATUSES`. Compile / runtime / time / memory are attributable **technical** failures. Queued, processing, system error, exec-format, provider unavailable, invalid response (incl. Judge0 status 4) and unknown status are **non-attributable** and never become a stored verdict. | Excellent foundation. Proposal reuses it unchanged. |
| Eligibility ([CODE] `models.py:509-` `adaptive_eligible_for`; `services.py:780-785`) | Legacy: PUBLISHED ∧ ORACLE_VERIFIED ∧ `verified_language` = submission language. **Canonical submissions are forced ineligible** (S10, practice-only, "policy uncalibrated"). | Under current code **no canonical-item attempt can ever become eligible evidence.** The research pipeline therefore depends on a future owner decision on derived eligibility (§E). |
| `ExecutionFailure` (`models.py:2799-2858`) | One row per provider failure; **no `CodeSubmission`** is created; `user` SET_NULL; carries runtime identity; "nothing that reads learner history may read this table". | The right separation. Needed for missingness monitoring (§A.9). |
| `SubmissionIdempotencyKey` (`models.py:2861-2928`; `submission_idempotency.py`) | Optional `Idempotency-Key` header; completion inside the submission transaction; same key + different payload refused. | Basis for duplicate-free events. Header is **optional**, so retries without it can still duplicate. |
| Onboarding rows ([CODE] `services.py:1003-1107`) | Self-reported "I know this topic" creates `CodeSubmission(status='accepted', language='python', code='# Skipped via Onboarding', adaptive_eligible=False)`. | A **self-report stored in the same table and status as a real acceptance**. Excluded from evidence by the boolean only; any analysis that counts attempts, exposures or acceptances without that filter is contaminated. |
| Run (scratchpad) ([CODE] `coding_views.py:787-900`) | Successful runs are not recorded; only provider failures are (`ExecutionFailure`, context RUN). | Process data and "incomplete attempts" are invisible. |
| `RecommendationLog` (`models.py:1329-1380`; written at `coding_views.py:1336-1354`) | `recommended_topic`, `engine_used`, `predicted_success_prob` (from the XAI payload), `problem_id` (**CharField**, not FK), `policy_version`, `served_adaptive_eligible` (question-level, frozen at exposure), `actual_result_correct` (closed by the **latest open log for (user, problem)** on the first eligible knowledge-evidence submission). | No candidate set, no propensities, no language, no question version, no certification state, no decision id carried to the submission. Closure by "latest open row" is an inferred join, not a recorded one. (GR-167 covers part of this.) |
| Selection ([CODE] `coding_views.py:232-379`) | Deterministic total order: difficulty band (300 Elo) → trusted first → exact difficulty gap → 24 h failed cooldown → attempt count → last attempt → id. Solved items hard-excluded. | Fully deterministic (ε = 0). Good for replay; supports **no** off-policy evaluation (R-plan §11.1). |
| Topics / prerequisites ([CODE] `models.py:266-306`; `management/commands/seed_dsa_dag.py`) | `Question.topic` is a **single FK**. Topics are **19 LeetCode tags** (Array, String, Math, …, Dynamic Programming) in a "DSA Masterclass" portal; 15 prerequisite edges; acyclicity enforced with NetworkX. | Not a CS1 KC model; single-tag; interview-prep taxonomy (§B). |
| Question versions & certification ([CODE] `QuestionVersion`, `QuestionVersionArtifact`, `CertificationEvidence`, `LanguageCertification` (append-only), `EducationalReview` (append-only), `VersionActivation` (append-only), `RuntimeIdentity`) | Content-addressed versions; per-language certification bound to runtime identity, policy version and digests. | Exactly the provenance a research event needs to reference. |

### 2.3 Research tooling

| Component | Facts [CODE] |
|---|---|
| `groups/kt_readiness.py` | One published filter contract: `adaptive_eligible` ∧ has question ∧ has topic ∧ status ∈ knowledge evidence. Read-only; verdicts NOT_READY / RESEARCH_READY / TRAINING_READY. |
| `groups/kt_leakage.py` | `temporal_split` is the only split constructor; `audit_causality` refuses features determined after the interaction. |
| `groups/kt_features.py` | Feature inventory with an UNSAFE class (execution time as a proxy; `glicko_*_after`). **Doc drift:** it says partial credit is not persisted and `hybrid_router.py:97-99` says per-case pass fractions are not on `CodeSubmission`; since D-core Phase 1 `case_results` stores per-case outcomes, so cases-passed is **derivable going forward** (not for historical rows). |
| `kt_dataset/` | Canonical interaction schema v2: `sequence_position` (ordinal) + `occurred_at` (never synthesised); per-row provenance and dataset hashes. |
| `kt_research/` | BKT, DKT, Transformer, temporal/gated Transformer, TA-GTKT; splits BY_LEARNER, BY_TIME, BY_LEARNER_HISTORY with leakage assertions; metrics AUC, accuracy, log-loss, RMSE. Results exist **only for ASSISTments 2009**. No PFA, Best-LR, LKT, Elo, ADF or item-mean baselines; no calibration metrics (ECE, reliability, slope). |
| `groups/agent/kt_signal.py` | File boundary between research and production; every reading carries `applicability` stating the model never saw a SparkLM learner. |

### 2.4 Findings from the inventory (proposed register candidates; for the lead to number)

| # | Finding | Severity (proposed) |
|---|---|---|
| E-F1 | Legacy Elo gains are scaled by Judge0 execution time and memory of the **first case** (`services.py:737, 859-865`) — a runtime/language/queue-load confound in the production rating, contradicting `kt_features`' own UNSAFE ruling. Research baselines must not inherit it. | Major (research validity) |
| E-F2 | Legacy Elo never updates item difficulty; it is not a two-sided Elo and cannot serve as the "Elo" rung of the model ladder as is. | Minor |
| E-F3 | `RecommendationLog` lacks language, question version, certification state, candidate set, propensities and a decision id echoed on submission; outcome closure is an inferred "latest open row" join (extends GR-167). | Major (for R2/R4) |
| E-F4 | Onboarding self-reports are stored as `accepted` `CodeSubmission` rows (Python, no code) distinguished only by `adaptive_eligible=False` and a code marker; no explicit event-type discriminator. | Minor |
| E-F5 | Run executions, render-to-submit time and abandonment are not recorded; incomplete attempts are invisible (extends the `learner_deliberation_time` MISSING item). | Minor |
| E-F6 | `CodeSubmission.submitted_at` is grading-completion time; request-received time is not recorded. Ordering of fast vs slow gradings across concurrent requests can differ from submit order. | Nit |
| E-F7 | No DB-level append-only guard on `groups_codesubmission` (unlike the evidence tables); `status`/`adaptive_eligible` are technically updatable by any role with UPDATE. | Minor |
| E-F8 | `adaptive_eligible` is one boolean; it cannot express *why* an attempt is or is not evidence (trust basis, technical failure, self-report, practice-only canonical). | Minor |
| E-F9 | Canonical submissions are forced ineligible (S10), so the research dataset cannot grow from canonical items until an owner decision on derived eligibility. | Major (dependency, by design) |
| E-F10 | KCs are 19 single-assignment LeetCode tags; no Q-matrix, no CS1 KCs, no per-language realization (extends GR-13). | Major (research validity) |
| E-F11 | Doc drift: `kt_features.py` and `hybrid_router.py` say per-case results are not persisted; `case_results` now persists them. | Nit |
| E-F12 | `CodeSubmission.user` is CASCADE: deleting an account deletes its learner history (good for erasure, incompatible with an append-only research ledger keyed to `User`). | Minor (governance design) |
| E-F13 | The coach's failure count includes technical failures and ineligible attempts, and hint delivery is not linked to the attempt stream; hints are an unrecorded confound for any learner model. | Minor |

---

## A. Trustworthy learner-event pipeline [PROPOSAL]

### A.1 Design principles

1. **Operational tables stay the source of truth for the product; the research ledger is the source of truth for analysis.** `CodeSubmission`, `ExecutionFailure`, `RecommendationLog` and friends keep serving the product unchanged. A new append-only `LearnerEvent` ledger records each event **once, at the moment it happens, inside the same transaction** as the operational write (a transactional outbox). Event and submission therefore cannot disagree, and the ledger never has to be reconstructed after the fact — the lesson `GlickoSnapshot` already learned ([CODE] `models.py:1777-1830`: "a plausible history presented as fact is worse than an admitted gap").
2. **Reuse, never re-decide.** Outcome semantics come from `execution_status` only; eligibility from `adaptive_eligible_for` / derived eligibility only; provenance from `execution_identity.submission_provenance` only. The ledger copies the decision that was made; it does not compute a second one.
3. **Evidence class is explicit.** Every event carries one `evidence_class`; no analysis has to infer it from a combination of booleans and status strings.
4. **Nothing is back-filled.** Events before the ledger exists are `historical-unknown`. Historical `CodeSubmission` rows may be exported to a *separate* legacy extract, labelled as such, never merged silently.
5. **Research data are pseudonymous at the boundary.** The ledger keeps an internal learner key; every export replaces it with a keyed pseudonym (§A.7). No code text, hidden-test data, usernames, e-mails or IP addresses leave in an extract.
6. **Consent is recorded per event** (the scope in force at the time), so later withdrawal rules can be applied mechanically.

### A.2 Event types

| `event_type` | Written when | Source today [CODE] | Ever knowledge evidence? |
|---|---|---|---|
| `DECISION` | The selector chooses what to serve (NextProblemView, agent recommendation, review queue). Carries the full policy context (§D.3). | `RecommendationLog` (partial) | Never (it is context) |
| `EXPOSURE` | The client confirms the item was rendered (client beacon with `decision_id`). | Missing | Never |
| `ATTEMPT` | A graded Submit is persisted (one per `CodeSubmission`). | `CodeSubmission` | Only if `evidence_class = KNOWLEDGE_EVIDENCE` |
| `PROVIDER_FAILURE` | The provider could not grade a Submit (no `CodeSubmission`). | `ExecutionFailure` (SUBMIT) | **Never** |
| `RUN` | A scratchpad Run executes (consented scope only; code digest only). | Not recorded (failures only) | Never (process data) |
| `HINT` | A hint/tutor response is delivered (coach tier, agent tutor context). | `AgenticCoachLog` (unlinked) | Never (intervention) |
| `SELF_REPORT` | Onboarding "I know this topic" and any future self-assessment. | `CodeSubmission` with `# Skipped via Onboarding` | **Never** |
| `ABANDON` | Derived by a nightly job: an `EXPOSURE` with no `ATTEMPT` within T_abandon [POLICY] and the learner moved on. Written as its own event with `derived=true` and the rule version. | Missing | Never |
| `ITEM_STATE` | A question version is activated, withdrawn, retired, certified or decertified for a language. | `VersionActivation`, `LanguageCertification`, status writers | Never (context for replay/quarantine) |
| `CONSENT` | A consent scope is granted or withdrawn. | Missing | Never |
| `DELAYED_TEST` | A response to a reserved isomorph item in a delayed, unaided test (R3+). | Missing | Distal outcome, separate stream |

### A.3 `LearnerEvent` schema (logical; field names indicative)

Common envelope (every event):

| Field | Type | Meaning / rule |
|---|---|---|
| `event_id` | UUID (time-ordered, e.g. UUIDv7) | Primary key. For `ATTEMPT`, **deterministic** = UUIDv5(namespace, `user_id ‖ idempotency_key`) when a key exists, so a replayed request cannot create a second event. |
| `schema_version` | smallint | Bumped on any field or semantic change. |
| `event_type` | enum (§A.2) | |
| `learner_key` | bigint | Internal user id. **Never exported**; replaced by the pseudonym at export. No FK to `User` (see §A.8). |
| `learner_seq` | bigint | Per-learner gap-free sequence number assigned under the existing per-user lock (`UserCodingProfile` row lock, [CODE] `services.py:757-761`). Total order within a learner. |
| `occurred_at` | timestamptz | **Database** `now()` (one clock), not the app server clock. |
| `received_at` | timestamptz, nullable | For `ATTEMPT`: when the Submit request arrived (closes E-F6). |
| `session_key` | uuid, nullable | Client session; a derived 30-minute-gap session [ASSUMPTION, standard heuristic] is computed at analysis time, never stored as truth. |
| `consent_scope` | smallint bitmask | Consent scopes in force at `occurred_at` (§A.8). |
| `app_release` | text | Deployed commit / release id. |
| `prev_hash`, `event_hash` | bytea(32) | Per-learner hash chain (§A.6). |

`ATTEMPT` payload:

| Field | Type | Source [CODE] / rule |
|---|---|---|
| `submission_id`, `submission_submitted_at` | bigint, timestamptz | `CodeSubmission` (partition key included, as `GlickoSnapshot` does). |
| `question_id` | int | |
| `question_version_id` | int, nullable | `CodeSubmission.question_version` — NULL means "no recorded version matches what ran", never a guess. |
| `question_content_digest`, `harness_digest`, `harness_generator_digest` | char(64), nullable | Copied from the submission. |
| `language` | text (canonical key) | Canonicalised via `common.languages`. |
| `runtime_identity_id`, `execution_assurance` | int, enum | PINNED / MONITORED / UNKNOWN — frozen at grading. |
| `trust_basis` | enum | `LEGACY_VERIFIED_LANGUAGE` (PUBLISHED ∧ ORACLE_VERIFIED ∧ verified_language = language) / `CANONICAL_CERTIFIED` (future derived eligibility) / `NONE`. |
| `certification_ref` | int, nullable | The `LanguageCertification` row in force for (version, language) at grading; NULL if none. |
| `cert_policy_version` | text, nullable | e.g. `cert-policy-1` (D7). |
| `outcome` | enum | ACCEPTED / WRONG_ANSWER / COMPILE_ERROR / RUNTIME_ERROR / TIME_LIMIT / MEMORY_LIMIT — exactly the stored status. |
| `evidence_class` | enum | §A.4. |
| `cases_total`, `cases_passed` | smallint, nullable | Derived from `case_results` at write time (NULL if absent). Partial credit for **future** modelling; not the primary target. |
| `first_fail_case_hash` | char(64), nullable | Hash of the case identity, never the case content (fault-family research, R-plan §5.6 item 3). |
| `attempt_index` | int | Number of **prior** `ATTEMPT` events for (learner, question, language) — prior only (causality rule, [CODE] `kt_leakage.py`). |
| `prior_knowledge_attempts` | int | Prior **evidence** attempts for the same triple. |
| `post_solve_repeat` | bool | An earlier ACCEPTED exists for (learner, question) — the existing farming guard's condition ([CODE] `services.py:766-768`). |
| `code_digest` | char(64) | SHA-256 of the stored code. Code text stays in the operational table. |
| `identical_to_previous` | bool | `code_digest` equals the learner's previous attempt on the same (question, language). |
| `decision_id` | uuid, nullable | The `DECISION` that served this item, echoed by the client and **verified server-side** (signed token); NULL = self-selected (topic browsing, direct link). |
| `hints_before` | smallint | `HINT` events for (learner, question) before this attempt. |
| `agent_assisted` | bool | The attempt was made inside an agent/tutor session. |
| `client_elapsed_ms` | int, nullable | Render-to-submit time from the client (closes the `learner_deliberation_time` gap). Client clocks are untrusted: bounded, and analysed as a noisy covariate only. |
| `learner_model_snapshot` | jsonb | Pre-interaction state of every armed and shadow estimator **as fed to the update** (Elo before, Glicko before — reusing `GlickoSnapshot` semantics; never `*_after`). |
| `idempotency_key_hash` | char(64), nullable | Hash of the client key. |

`PROVIDER_FAILURE` payload: `question_id`, `question_version_id` (if resolvable), `language`, `runtime_identity_id`, `outcome` (the non-attributable class), `provider_status_id`, `category`, `retryable`, `case_index`, `decision_id`, `idempotency_key_hash`. No code, no output. Mirrors `ExecutionFailure`.

`HINT` payload: `question_id`, `language`, `tier` (coach escalation tier / agent tool), `source` (llm / fallback), `trigger_attempt_event_id`, `content_digest` (never the hint text in research extracts; hint text may echo learner code).

### A.4 Outcome and evidence semantics

| Situation | Stored verdict [CODE] | `evidence_class` [PROPOSAL] | Primary-analysis rule [PROPOSAL] | Pre-registered sensitivity analysis |
|---|---|---|---|---|
| Accepted on an eligible item/language | accepted | `KNOWLEDGE_EVIDENCE` | y = 1 | — |
| Wrong answer on an eligible item/language | wrong_answer | `KNOWLEDGE_EVIDENCE` | y = 0 | Misclassification-aware likelihood with per-cell fa/fr once R1 exists (GR-49, GR-166) |
| Compile error | compile_error | `TECHNICAL_FAILURE` | Excluded from y; counted as a process covariate (`prior_technical_failures`) | Exploratory "syntax" signal per language, labelled exploratory |
| Runtime error | runtime_error | `TECHNICAL_FAILURE` | Excluded from y | Treat as y = 0 (some runtime errors are logic errors, e.g. index out of range) |
| Time limit | time_limit | `TECHNICAL_FAILURE` | Excluded from y | Treat as y = 0 — a TLE can reflect an algorithmic-knowledge gap (O(n²)) as well as an infinite loop; the direction of bias is unknown, so both are reported |
| Memory limit | memory_limit | `TECHNICAL_FAILURE` | Excluded from y | As TLE |
| Provider failure (queued/processing/system/exec-format/unavailable/invalid incl. status 4/unknown; grading deadline exceeded) | **none** (no submission) | `PROVIDER_FAILURE` | **Never learner evidence, never imputed.** Enters missingness monitoring only (§A.9) | Informative-missingness check per language/runtime |
| Any verdict on an item not eligible for that language (unverified legacy, canonical practice-only, BLOCKED/RETIRED) | as graded | `INELIGIBLE_ITEM` | Excluded from y and from every estimator | Separate exploratory "untrusted" stream, never pooled |
| Onboarding self-report | accepted (synthetic) | `SELF_REPORT` | Excluded from everything except "learner claimed topic" covariate | — |
| Exposure with no attempt | — | `ABANDON` (derived) | Not y = 0. Modelled as missingness | Pattern-mixture sensitivity analysis [STANDARD METHOD] |
| Run (scratchpad) | — | `RUN` | Never y | Process-mining features, exploratory |
| Post-solve repeat | as graded | `KNOWLEDGE_EVIDENCE` with `post_solve_repeat = true` | Excluded from the **first-attempt** primary target; included in the all-attempts secondary target only after a spacing threshold [POLICY] | Retention analyses (R4, E-L1) |

**Primary prediction target [PROPOSAL]:** correctness of the **first knowledge-evidence attempt** per (learner, item version, language). Repeated attempts on the same item within minutes are mostly debugging of one program; they are highly dependent and dominated by within-item feedback. All-attempts prediction is a pre-registered secondary target.

### A.5 Duplicates and retries

1. **Make the idempotency key mandatory for the first-party client** [PROPOSAL]: the frontend generates one per Submit click and reuses it on retry. The server keeps accepting key-less requests (backwards compatibility) but marks their events `idempotency = ABSENT`, and the data-quality report counts them.
2. `ATTEMPT.event_id` is derived from the key (§A.3), so a replay that the existing protocol already refuses to re-grade also cannot create a second event. The event is written inside `apply_submission`'s transaction next to `on_persisted` ([CODE] `services.py:798-799`), so it commits or rolls back with the submission.
3. **Content duplicates** (same `code_digest`, same item, same language, within Δ_dup seconds [POLICY]) are kept as events and flagged `identical_to_previous`. The pre-registered analysis rule collapses consecutive identical resubmissions with identical outcome into one attempt.
4. `PROVIDER_FAILURE` followed by a successful retry with the same key: both events exist; the failure is never evidence, the success is one attempt. The pair is linked by `idempotency_key_hash`.

### A.6 Time ordering and integrity

| Mechanism | What it protects against | What it does **not** protect against |
|---|---|---|
| `learner_seq` assigned under the per-user lock | Ambiguous order of a learner's events; silent gaps (a gap is detectable) | Cross-learner ordering (use `occurred_at`) |
| Single clock (`now()` of the database) | App-server clock skew | Client clock skew (`client_elapsed_ms` is untrusted) |
| **Append-only enforcement:** a `BEFORE UPDATE OR DELETE` trigger raising an exception, plus `REVOKE UPDATE, DELETE, TRUNCATE` from the application role, and the table in every deny-list — the same pattern as the existing evidence tables and `JUDGE0_LEDGER_IMMUTABLE` ([REGISTER] GR-175) | Accidental or application-level edits | A database superuser |
| **Per-learner hash chain:** `event_hash = SHA-256(prev_hash ‖ canonical_json(envelope + payload without learner_key))` | Undetected deletion, insertion or reordering inside a learner stream by any role that cannot rewrite the whole chain | A superuser who recomputes the entire chain |
| **External anchoring:** a daily Merkle root over all events of the day, written to an append-only `EventAnchor` table **and** exported as a digest the owner keeps outside the database (e.g. a dated commit in a private repository) | Whole-chain rewrites after the anchor date | Tampering before the first anchor |
| **Verification job** (read-only): recomputes chains and anchors; reports breaks | — | — |

Honest limit: a hash chain gives **tamper evidence**, not tamper prevention, and only from the first external anchor onward. Hashing excludes `learner_key`, so erasing the pseudonym mapping (§A.8) does not break verification.

### A.7 Learner and item identifiers

- **Research pseudonym** `rid = HMAC-SHA256(K_study, "learner:" ‖ learner_key)`, truncated to 128 bits, computed **at export**. `K_study` is a per-study secret held by the owner outside the database and outside the repository [OWNER: key custody, OD-R8]. Different studies get different keys, so extracts cannot be linked across studies without the owner.
- **Item identifier** = (`question_version` digest, `language`). Content-addressed and stable; it carries no learner information. Hidden test cases are never exported; case identities are exported only as hashes.
- **Small-cell suppression** before any publication: no stratum count below k_min [POLICY] (R-plan §13.2). At SparkLM's size, rare (language × KC × subgroup) cells are re-identifying.

### A.8 Privacy, access control, consent, retention and deletion

| Area | Proposal |
|---|---|
| **Access** | A dedicated read-only research role granted SELECT on an **export view** only (no code, no hint text, no `learner_key`), never on the operational tables. Named researchers; access logged. The ledger writer is the application role with INSERT only. Follows the existing roles-and-grants pattern (`docs/PRODUCTION_ROLES_AND_GRANTS.md`). |
| **Third parties** | No research event or extract flows to n8n, Gemini, Sentry or any LLM prompt until GR-16, GR-59, GR-76, GR-84 and GR-143 are resolved and disclosed (R-plan §13.1). Sentry `send_default_pii` and URL scrubbing to be verified before R2 [ASSUMPTION: current Sentry config not audited in this unit]. |
| **Consent record** | Append-only `ConsentRecord(learner_key, consent_version, scope_bitmask, action GRANT/WITHDRAW, occurred_at, evidence_digest)`. Scopes: (a) platform use; (b) research use of event logs; (c) randomized selection; (d) delayed tests; (e) demographic questions; (f) third-party LLM processing; (g) retention of code for the real-fault corpus. Each `LearnerEvent` carries the scope bitmask in force. |
| **Extract filter** | An event is exportable for study S only if scope (b) was granted at `occurred_at` **and** is not currently withdrawn (whether withdrawal also removes past events is [OWNER]; default proposal: yes, unless a published analysis has already frozen it, which the consent form must say). |
| **Existing 5 learners** | Excluded from every research extract unless retrospectively consented or an ethics-approved waiver exists (OD-R9). |
| **Minors** | Excluded until a parental-consent route exists [OWNER]. |
| **Retention** | Operational code text: product retention period [OWNER]. Research ledger: fixed study retention [OWNER]; events past retention are deleted by partition drop (monthly partitions, same pattern as `CodeSubmission`), which is an explicit, logged, owner-authorized action rather than an UPDATE. |
| **Deletion / erasure** | Account deletion today cascades `CodeSubmission` ([CODE] E-F12). The ledger has no FK to `User`; erasure = (1) delete the learner's events from the operational ledger **or** replace `learner_key` by a tombstone value, (2) write a `CONSENT`/erasure tombstone, (3) record the erasure in the next anchor. Because hashes exclude `learner_key`, chain verification survives. Whether pseudonymous data held after erasure still counts as personal data depends on jurisdiction (DPDP Act 2023 / GDPR candidates, R-plan §13.2) — **[OWNER], not legal advice**. |
| **Minimization** | Export view carries only fields named in the study's pre-registration. Free text never exported. |

### A.9 Missingness and data-quality monitoring

A read-only command (same shape as `kt_data_readiness` / `routing_data_readiness`) produces a daily report; thresholds are [POLICY]:

| Check | Why |
|---|---|
| Event counts per day × language × event type × evidence class | Basic volume; any language with zero `KNOWLEDGE_EVIDENCE` is visible |
| **Provider-failure rate per language × runtime identity**, and per learner | If Java fails more often than Python, Java learners' evidence is **missing not at random**; per-language models would be biased toward learners who were lucky with the provider |
| Exposure → attempt conversion, abandonment rate per language and difficulty band | Abandonment is informative; a model that ignores it overestimates success on hard items |
| Provenance completeness: % `question_version` NULL, % `runtime_identity` NULL, % `execution_assurance = UNKNOWN`, % `certification_ref` NULL among `KNOWLEDGE_EVIDENCE` | An evidence event without provenance is quarantined from confirmatory analyses |
| `learner_seq` gaps; `occurred_at` non-monotone within a learner; hash-chain and anchor verification | Integrity |
| Idempotency `ABSENT` share; `identical_to_previous` share | Duplicate pressure |
| Agreement between ledger and operational tables (every `CodeSubmission` has exactly one `ATTEMPT`; every `ExecutionFailure`(SUBMIT) has one `PROVIDER_FAILURE`) | Outbox correctness |
| GlickoSnapshot continuity `rating_after(n) = rating_before(n+1)` (already designed, [CODE] `models.py` GlickoSnapshot docstring) | Missing shadow updates |
| Consent-scope mix; events written with scope (b) absent | Must be excluded from extracts |
| Item-state changes during a study (`ITEM_STATE`): certification withdrawn, version deactivated | Triggers pre-registered deterministic replay / quarantine (R-plan §10 item 18) |

### A.10 Mapping onto existing tables

| Need | Exists [CODE] | Gap [PROPOSAL] |
|---|---|---|
| Outcome semantics | `execution_status._TABLE`, `KNOWLEDGE_EVIDENCE_STATUSES` | none — reuse |
| Frozen eligibility | `CodeSubmission.adaptive_eligible` | add `evidence_class`, `trust_basis`, `certification_ref` (on the event, not by altering the partitioned table) |
| Execution provenance | `CodeSubmission` provenance fields; `RuntimeIdentity` | copy into the event |
| Question version | `CodeSubmission.question_version`; `QuestionVersion`; `LanguageCertification` | none |
| Idempotency | `SubmissionIdempotencyKey` (optional header) | make the client always send it; derive `event_id` from it |
| Provider failures | `ExecutionFailure` | mirror as `PROVIDER_FAILURE` event with `decision_id` |
| Pre-interaction model state | `GlickoSnapshot` (shadow only) | generalise to `learner_model_snapshot` for every armed/shadow estimator |
| Decision context | `RecommendationLog` (topic, problem, engine, policy version, p̂, served trust) | new `DECISION` event with candidate set and propensities (§D.3) |
| Exposure | — | client beacon `EXPOSURE` |
| Hints | `AgenticCoachLog` (unlinked) | `HINT` event linked to attempts |
| Run / abandonment / deliberation | — | `RUN`, derived `ABANDON`, `client_elapsed_ms` |
| Self-report | onboarding `CodeSubmission` rows | `SELF_REPORT` event (the operational rows may stay for deduplication) |
| Consent | — | `ConsentRecord` |
| Per-learner order and integrity | per-user row lock exists | `learner_seq`, hash chain, anchors, append-only trigger |
| Pseudonymous export | `kt_dataset` canonical schema with per-row provenance | export view + HMAC pseudonyms; map to `kt_dataset` schema v3 (adds `language`, `item_version`, `evidence_class`, `kc_set`) |

Migration cost [PROPOSAL]: one new partitioned table (`LearnerEvent`), `ConsentRecord`, `EventAnchor`; no change to `CodeSubmission`'s columns (avoids touching the partitioned table and its partition-creation command). Only an authorized milestone may create it (COMMON_RULES: only Agent C may create a migration in QP-G95, so this is QP-G97+ work).

---

## B. Knowledge-component taxonomy [PROPOSAL]

### B.1 Starting point [CODE]

`Question.topic` is one foreign key; the 19 topics are LeetCode tags in a "DSA Masterclass" portal ("Array", "String", "Math", "Bit Manipulation", "Hash Table", "Two Pointers", "Stack", "Binary Search", "Linked List", "Greedy", "Tree", "Trie", "Backtracking", "Depth-First Search", "Breadth-First Search", "Graph", "Union Find", "Divide and Conquer", "Dynamic Programming") with 15 prerequisite edges (`seed_dsa_dag.py`). These are **interview-prep problem categories, not CS1 skills**: "Array" covers both "index into a list" and "two-pointer partitioning"; a typical item needs several skills but carries one tag; and nothing distinguishes language-specific realisation (Java `.equals`, C integer width).

**Decision:** keep `Topic` for navigation and the existing curriculum DAG (the product depends on it). Add a separate, versioned **KC model** with a many-to-many, per-language **Q-matrix**. The two are linked by a mapping table, not merged.

### B.2 Structure

Three layers:

1. **Conceptual KCs (C-KCs)** — language-neutral skills of introductory programming.
2. **Language realisation KCs (L-KCs)** — the same concept as it must be expressed in one language where the languages genuinely differ; tagged only for the languages where the difference is required for a correct solution.
3. **Algorithmic-pattern KCs (A-KCs)** — the existing DSA layer (two pointers, BFS/DFS, DP …), retained for the advanced bank and mapped from current topics.

Every KC has: id; name; **definition**; **observable skill statements** ("Given …, the learner can …"); inclusion and exclusion criteria; 2 positive and 2 negative exemplar items; common misconceptions (linked to the per-language mutation-operator catalogue of GR-92 so that fault families and KCs share a vocabulary); prerequisite KCs; languages where an L-KC applies.

### B.3 Candidate C-KCs (draft v0, for expert review — not validated)

| id | KC | Observable skill (examples) |
|---|---|---|
| C01 | Expressions, operators and types | Predicts and writes arithmetic with integer division, modulo, precedence; chooses the right numeric type |
| C02 | Variables, assignment and state tracing | Traces variable values through a sequence of assignments; swaps values correctly |
| C03 | Boolean logic and comparison | Writes compound conditions; applies De Morgan; avoids `=` vs `==` confusion |
| C04 | Selection (if / else-if / else) | Covers all branches of a case analysis; orders overlapping conditions correctly |
| C05 | Definite iteration | Writes a loop that runs exactly the required number of times; correct bounds (off-by-one) |
| C06 | Indefinite iteration and termination | Writes a while loop with a correct guard and progress; sentinel handling |
| C07 | Nested iteration | Writes loops over pairs / 2-D structures with correct inner bounds |
| C08 | Functions: parameters and return | Returns (not prints) the value; uses parameters rather than globals; respects the function signature (the function-binding contract, 2026-10-14) |
| C09 | Accumulation patterns | Sum / count / min / max / running product with correct initialisation |
| C10 | Search with early exit | Linear search, flag variables, `break`/early `return`, "not found" value |
| C11 | Strings: indexing, slicing, character operations | Character access, substring, case, building strings |
| C12 | Linear collections (arrays / lists) | Index, traverse, build, bounds; copying vs aliasing |
| C13 | 2-D collections | Row/column traversal; jagged vs rectangular |
| C14 | Associative collections (maps, sets) | Counting with a map; membership; key existence |
| C15 | Recursion | Base case, progress toward base case, combining results |
| C16 | Sorting and ordering (use, not implementation) | Uses a library sort / comparator correctly; stable vs unstable awareness |
| C17 | Edge cases and input domain | Handles empty input, single element, negatives, boundaries stated in the specification |
| C18 | Numeric representation | Overflow, integer width, floating-point comparison and formatting |
| C19 | Efficiency awareness | Chooses an approach within the stated limits (relevant when TIME_LIMIT appears) |

Candidate L-KCs (only where realisation is required for correctness):

| id | Language(s) | L-KC |
|---|---|---|
| L-JAVA-STREQ | Java | String/object equality (`equals` vs `==`) |
| L-JAVA-INTW / L-C-INTW / L-CPP-INTW | Java, C, C++ | Fixed-width integers; `int` vs `long`; overflow (GR-139) |
| L-JS-COERCE | JavaScript | Type coercion, `===`; numbers are doubles (int64 returns unsupported, D5) |
| L-PY-DYN | Python | Dynamic typing pitfalls; integer division `//` vs `/` |
| L-C-ARR | C | Arrays as pointers; length passed separately; `char` arrays and the terminator |
| L-CPP-STL | C++ | `std::vector` / `std::string` / references in function signatures |
| L-JAVA-COLL | Java | `ArrayList` / `HashMap` generics and boxing |

A-KCs: map the current 19 topics one-to-one at first (A-ARRAY-PATTERNS, A-TWO-POINTERS, …), then revise with experts; most are beyond CS1 and will mostly co-occur with C-KCs.

Size rationale: ~19 C-KCs keeps the number of KC parameters small enough to estimate per language with modest data (§C.3); finer KCs can be split later by Learning Factors Analysis-style refinement [STANDARD METHOD] once data exist.

### B.4 Multi-KC tagging rules

1. **Unit of tagging:** (question version, language, KC) — a binary decision q ∈ {0, 1}. The Q-matrix is per language because realisation KCs differ (C18 / L-…-INTW matter in C and Java but may not in Python).
2. **Necessity criterion:** tag a KC only if **a solution that fails to apply it fails at least one hidden case** of that version in that language (or would, by a stated reason). Incidental use is not tagged.
3. **Role:** exactly one `primary` KC; at most two `secondary` KCs [POLICY: cap 3 total]. Items that genuinely need more are flagged `COMPOSITE` and are used for transfer tests, not for KC-level mastery updates.
4. **Ubiquitous KCs** (e.g. C08 under the function-binding contract) are tagged only when non-trivial (multiple return paths, required parameter use); otherwise recorded as `UBIQUITOUS` and excluded from KC credit to avoid every item crediting the same KC.
5. **Combination assumption** declared per model: additive/compensatory (PFA, AFM, LKT) vs conjunctive (DINA-style) [STANDARD METHOD]. The Q-matrix itself does not assume either.
6. **Blindness:** taggers see the learner-visible statement and the reference solution for that language; they never see learner performance data. Tags are frozen (digest) before any outcome data for those items are read — otherwise tagging can encode outcomes (tagging leakage).
7. **Versioning:** the Q-matrix has a version and digest; every model fit, every `DECISION` and every report records `q_matrix_version`. A new question version inherits tags only after a reviewer confirms them.

### B.5 Expert review and adjudication

| Step | Rule |
|---|---|
| Codebook | Written definitions, criteria and exemplars (B.2–B.4); version-controlled. |
| Calibration round | Both taggers tag ~20 items [ASSUMPTION] not used for reliability; discuss; revise the codebook; freeze it. |
| Reliability round | ≥ 2 **independent people** tag the same sample (blind to each other). Single-developer projects have a structural independence deficit (R-plan §4.2): the second tagger must be a different person [OWNER, OD-R4]. An LLM may be a third *screener* only, never a rater counted for reliability (prior LLM-screener validity r = 0.07, GR-22 [REGISTER]); not Gemini while GR-143 is open. |
| Adjudication | Disagreements go to a third expert or a recorded consensus meeting; each decision records the rationale and the codebook clause. Adjudicated tags become `ADJUDICATED`. |
| Drift checks | Every N new items [POLICY], a random 10% [ASSUMPTION] is double-tagged again to detect drift. |

### B.6 Reliability statistics and targets [STANDARD METHOD]

| Statistic | Use |
|---|---|
| **Cohen's κ** per KC (two raters) with a bootstrap CI over items | Primary when exactly two raters tag every item |
| **Fleiss' κ** per KC | ≥ 3 raters, each item rated by the same number of raters |
| **Krippendorff's α** (nominal) per KC and overall | Primary summary: any number of raters, missing ratings allowed |
| Raw agreement, positive and negative agreement, and **PABAK** | Always reported alongside κ: for rare KCs, κ can be low despite high agreement (the "kappa paradox" — prevalence and bias effects) |
| Q-matrix-level agreement | Proportion of items whose full KC set matches; primary-KC agreement |

Targets [POLICY, proposed defaults following Krippendorff's commonly cited conventions — to be verified]: α ≥ 0.80 for a KC to be used in confirmatory analyses or policy decisions; 0.667 ≤ α < 0.80 exploratory only; α < 0.667 → revise, merge or drop the KC. Reliability is reported **per language** where L-KCs apply.

Sample size [WORKED EXAMPLE]: for a binary tagging decision, a κ estimate needs enough **positive** items per KC; with a KC prevalence of 10% [ASSUMPTION], 200 tagged item-language cells yield ~20 positives, which gives a wide CI. Rare KCs therefore need targeted sampling (oversample items likely to carry them) and the report states the sampling design. Tagging does not require trusted items, so reliability work can start on the full draft bank in R0; but untrusted items may have flawed statements (GR-31), so tags on them are `PROVISIONAL` until the item is certified.

### B.7 Prerequisites

- A **KC prerequisite DAG**, separate from the Topic DAG, authored by experts with a rationale and a strength (`strong` / `weak`) per edge; acyclicity enforced as `TopicPrerequisite.clean` already does with NetworkX ([CODE] `models.py:290-299`).
- **Soft, not hard:** until validated, prerequisites are a *soft* constraint in selection (ordering penalty), never a block. The existing hard gate `CURRICULUM_GATE_ENFORCE` ([CODE] `coding_views.py:1227-1238`) stays a product decision, not a research one.
- **Empirical checks (R3+, exploratory):** for edge A → B, success on B items should be rarer among learners whose A-mastery estimate is low; fit with a learner random effect. A prerequisite edge is never "validated" by one dataset.

### B.8 Uncertainty and untagged items

| Tag status (per item version × language) | Allowed use |
|---|---|
| `UNTAGGED` | Item-level parameters only (item mean, Elo item rating); contributes to a single `KC-UNKNOWN` bucket; never moves a named KC's mastery |
| `PROVISIONAL` (one rater) | Exploratory models only |
| `DISPUTED` (adjudication pending) | Excluded from confirmatory fits; sensitivity analysis with each candidate tag set |
| `ADJUDICATED` | All uses |

Model-side uncertainty: report KC-level estimates with intervals; models that can carry Q-matrix uncertainty (e.g. weighting q by adjudication confidence) are exploratory.

### B.9 Empirical KC validation (R3+, needs data)

- **Learning curves per KC** (error rate vs opportunity count, per language) and the **Additive Factors Model** (AFM) [STANDARD METHOD]: a KC whose curve does not decline, or that fits worse than splitting/merging it, is suspect.
- **KC-model comparison** by learner-grouped cross-validated log-loss: item-only vs current 19 topics vs C-KC Q-matrix vs C+L Q-matrix. Pre-registered; Holm across comparisons.
- Prerequisites: see B.7.
- None of this is possible with 5 learners; public programming datasets (CodeWorkout / FalconCode, permission GR-44 / OD-R6) are the only R0 option, and they carry their own KC labels, so a mapping study is needed.

---

## C. Learner-model comparison plan [PROPOSAL]

### C.1 Common protocol (applies to every model)

| Element | Rule |
|---|---|
| **Claim targeted** | C7 "model M predicts better than baseline B" and C8 "model is calibrated by stratum" (R-plan §14). Both **NOT PERMITTED** today. |
| **Prediction target** | Primary: y = correctness of the first `KNOWLEDGE_EVIDENCE` attempt per (learner, item version, language) (§A.4). Secondary: all knowledge-evidence attempts. Technical failures, provider failures, ineligible items, self-reports never enter y. |
| **Prequential protocol** | Every prediction for event t uses only events with `learner_seq` < t for that learner **and** item/KC parameters fitted on data available before t's split boundary. Online models (Elo, ADF) are scored *predict-then-update*. |
| **Splits** (all three reported; primary pre-registered) | (S1) **learner-grouped K-fold** (generalisation to new learners); (S2) **forward-chaining temporal** with a global time cut (what production would have seen — prevents item parameters learned from the future of *other* learners); (S3) within-learner history split (the existing `BY_LEARNER_HISTORY`, [CODE] `kt_research/splits.py`), reported only as secondary because it lets item parameters learn from other learners' later events. Optional (S4) item-grouped split for new-item cold start. Hyperparameters tuned in an inner learner-grouped loop only. |
| **Metrics** [STANDARD METHOD] | Primary: **log-loss** (proper scoring rule). Secondary: Brier score (with reliability/resolution decomposition), AUC, accuracy at 0.5 (descriptive only). Calibration: calibration-in-the-large and slope by logistic recalibration, **ECE with equal-mass bins**, reliability diagram with per-bin CIs. Decision error at the mastery threshold τ_m [POLICY]: false mastery, false non-mastery. |
| **Comparison** | Paired difference in mean log-loss computed **per learner**, then a learner-level cluster bootstrap CI (or a paired t on per-learner means); Holm correction across the ladder (R-plan §6.9). With few learners, report "insufficient learners" instead of an interval (§C.3). |
| **Strata** | Language (always, never pooled for claims); execution kind (only `function` certifiable, GR-138); difficulty rung; KC (ADJUDICATED tags only); learner subgroup (prior-experience tertile, new vs returning; demographic only with consent and ethics, R-plan §7.3). Strata estimated inside one hierarchical recalibration model with partial pooling; below n_min [POLICY] the cell is reported as "insufficient data", never dropped. |
| **Grader error** | Every model is fit twice once R1 exists: (a) standard likelihood; (b) misclassification-aware likelihood P(y_obs = 1) = p(1 − fr) + (1 − p)·fa with per-cell fa/fr (GR-49) — and, because point values ignore their own uncertainty (GR-166), (c) a sensitivity sweep over the certified bounds. |
| **Baselines** | Every model is compared against base rate and item mean (C.2); no model is compared only with another complex model. |
| **Reproducibility** | Dataset fingerprint, split hash, seed, preprocessing version, Q-matrix version and code commit recorded per run — the existing `kt_research` metrics CSV already carries the first four ([CODE] `kt_research/results/assist2009_metrics.csv` header). |

### C.2 The ladder

For each rung: inputs, parameters, leakage risks, complexity, specific rejection conditions. All rungs predict y ∈ {0, 1} as defined in C.1.

| Rung | Model [STANDARD METHOD] | Inputs | Parameters (K KCs, J item-language cells, N learners, L = 5 languages) | Leakage risks specific to it | Compute | Specific rejection condition |
|---|---|---|---|---|---|---|
| M-2 | **Base rate** | language | L | None beyond split hygiene | O(n) | — (it is the floor) |
| M-1 | **Item mean** (per item version × language, shrunk to the KC/language mean — empirical Bayes) | item, language | J (+ shrinkage hyperparameters) | Item means computed on test learners (must be train-only); repeated attempts inflate means (use first attempts) | O(n) | — (the floor every learner model must beat) |
| M0 | **Two-sided Elo** for education (learner ability θ and item difficulty b updated online; uncertainty-based step size) | learner, item, language; order of events | N + J online; 2–3 hyperparameters (step function) | Online item updates must use only past events; global re-fit then "evaluate" leaks. **Not** the legacy production Elo (E-F1, E-F2): the legacy rule is evaluated separately as "status quo", with its execution-time multipliers, to quantify that confound | O(1) per update; trivially production-viable | Fails to beat M-1 on log-loss in S1 and S2 |
| M0g | **Glicko-2 shadow** (existing, [CODE] `groups/glicko.py`) | as Elo + rating deviation | as Elo + RD, volatility | Only `*_before` values are admissible (already enforced) | O(1) per update | as M0; additionally RD coverage (does the stated uncertainty cover outcomes?) |
| M1 | **ADF / Stage-0 Bayesian update** (assumed density filtering of a logistic ability posterior; Round 2.1 Stage 0 [PRIOR REPORT]) | learner, item difficulty (fixed from calibration), outcome | per-learner posterior mean/variance; item difficulties from a calibration sample | Item difficulties calibrated on test learners; prior chosen after seeing outcomes. Known under-coverage 0.77–0.87 under noisy labels in simulation (GR-49) | O(1) per update | Interval coverage of θ outside a pre-registered band in simulation; fails to beat M0 |
| M2a | **PFA** (logit p = Σ_k q_jk (β_k + γ_k s_ik + ρ_k f_ik), s/f = prior successes/failures on KC k) | Q-matrix (ADJUDICATED), prior counts per KC | 3K (+ L language intercepts, + L×K interactions only if pre-registered) | Counts must be **prior** counts; Q-matrix must be frozen before outcomes (B.4.6); including the current attempt in s/f is the classic bug | Logistic regression, seconds | Fails to beat M-1/M0; KC coefficients unstable in learner bootstrap (sign flips of γ_k in > x% of resamples [POLICY]) |
| M2b | **Best-LR** (logistic regression with item and KC indicators plus prior success/failure counts per KC and in total; the family reported as competitive with deep KT on many benchmarks — verify citation) | as PFA + item indicators | J + 2K + few | Item indicators fitted on test learners; same count rules | Seconds–minutes | Overfits item indicators at small n (train–test log-loss gap > pre-registered bound) |
| M3 | **LKT with recency** (Logistic Knowledge Tracing framework: PFA-style features plus recency-weighted features such as power-law decay of time since last practice and decayed success proportions) | as PFA + time gaps (from `occurred_at`) | ~3–4K + decay parameter(s) (shared d, or per KC only if pre-registered) | Time features must look backward only; `client_elapsed_ms` is untrusted; time gaps confounded by the scheduler (GR-41) — log scheduler state at decision (§D.3) | Seconds–minutes (non-linear decay parameter by grid or profile likelihood) | Recency term adds nothing over M2a in S2 (Holm-adjusted); decay estimate at a boundary of its grid |
| M4 | **BKT** (reference only; exists in `kt_research`) | KC sequences | 4 per KC | Fitting per KC on test learners | EM, seconds | Identifiability problems (degenerate guess/slip) |
| M5 | **Transformer KT** (attention-based KT, e.g. SAKT/AKT/SAINT family; `TransformerKT` and TA-GTKT already in `kt_research`) — **offline research candidate only** | sequences of (item, KC, outcome, time features) | ~10⁴–10⁶ (the repository's default hidden/embedding 64, 2 layers, 4 heads [CODE] `kt_research/neural.py:275, 769`) | Future masking; chunk-boundary leakage; item embeddings learned from test learners in S3; padding; label leakage via `*_after` features (refused today) or via `execution_time_ms` (UNSAFE) | GPU-preferable training; O(L_seq²·d) attention; **never on the web tier** ([CODE] `agent/kt_signal.py`) | Gain over the best of M2a/M2b/M3 below a pre-registered practical margin (e.g. Δ log-loss < 0.005 [POLICY]); any calibration or subgroup failure; no per-KC mastery/uncertainty for the policy without an extra interpretable head |

Also evaluated, never as a candidate: the **legacy production estimators** (legacy Elo with multipliers, lifetime mastery accuracy, rule-based HLR) as "status quo" rows, so the cost of each known confound is quantified rather than assumed.

### C.3 Data requirements and power — honestly, with 5 learners

**Today: no rung can be compared on SparkLM data.** 0 eligible interactions (GR-01). Everything below is planning arithmetic.

1. **Learners, not attempts, are the unit of generalisation.** Learner-grouped CV with 5 learners is leave-one-learner-out on 5 clusters; a bootstrap or sandwich interval from 5 clusters is not credible (R-plan §6.5–6.6: treat J < 40 as "few" [ASSUMPTION]). Proposed reporting rule [POLICY]: below N_min = 30 consented learners with ≥ 10 first-attempt evidence events each, SparkLM model comparisons are **descriptive only**, and no "better than" statement is made.
2. **Model-comparison sample size** [STANDARD METHOD]: with d_i = learner i's mean log-loss difference between two models, n_learners ≈ (z_{1−α/2} + z_{1−β})² σ_d² / Δ².
   [WORKED EXAMPLE] (z sum)² = 7.849; [ASSUMPTION] σ_d = 0.05, Δ = 0.01 → 7.849 × 0.0025 / 0.0001 ≈ **196 learners**; σ_d = 0.03 → ≈ **71**. Holm across a 7-rung ladder raises these. σ_d is unknown until a pilot (R3).
3. **Parameters vs events.** Events-per-parameter heuristics for logistic models (the "10 events per variable" rule and its critics; newer prediction-model sample-size criteria — verify citations) give, as an order of magnitude only: [WORKED EXAMPLE] PFA with K = 19 C-KCs → 57 parameters; at a minority-outcome rate of 0.35 [ASSUMPTION] and 10 minority events per parameter: 57 × 10 / 0.35 ≈ **1,630 first-attempt evidence events**, *after* the design effect for learner clustering (R-plan §6.2: DEFF = 1 + (m − 1)ρ; with m = 20, ρ = 0.2 → 4.8) → ≈ **7,800**. A Transformer with ~10⁵ parameters is outside any SparkLM horizon; the repository's own ASSISTments 2009 run evaluated on 44,254 test interactions ([CODE] metrics CSV), i.e. a training set of order 10⁵.
4. **Calibration per stratum** (R-plan §7.3): ±0.05 per bin at p = 0.5 with DEFF 4.8 needs ≈ 1,844 evidence attempts **per bin per stratum**; 5 bins × 5 languages ≈ **46,000**. At ±0.10 ≈ 461 per bin → ≈ **11,500**. Hence the first calibration analysis is pre-registered as coarse (5 bins, language only).
5. **Item-mean cells:** [WORKED EXAMPLE] the R-plan supply target of 130 items × 5 languages = 650 cells; a per-cell first-attempt proportion with SE ≈ 0.1 at p = 0.5 needs ~25 first attempts per cell → ~16,000 — which is why M-1 shrinks to KC/language means.
6. **What *is* feasible now (R0):** (a) **simulation** — synthetic learners generated from known PFA/LKT models with injected grader error (fa, fr) and provider-failure missingness, pushed through the real `kt_dataset` schema and the ladder, to check parameter recovery, calibration-metric behaviour, and leakage audits; (b) **public programming datasets** (CodeWorkout, FalconCode) once the owner permits (GR-44 / OD-R6), as a method rehearsal and external-validity check; ASSISTments 2009 (already local) only as a pipeline smoke test, never as evidence about programming.

### C.4 Rejection rules (pre-registered; apply to every rung)

A rung is **rejected for production use** if any holds:
1. It does not beat M-1 (item mean) on log-loss with a Holm-adjusted paired CI excluding zero in S1 **and** S2 (once N ≥ N_min).
2. Calibration slope outside [0.8, 1.2] or ECE above ε_cal [POLICY] in **any** language stratum with adequate n, after recalibration (Platt or isotonic, fitted on held-out learners per language, version recorded).
3. A subgroup calibration gap above τ_sub [POLICY] that the owner has not accepted in writing (R-plan OD-R13 on the calibration-vs-error-rate trade-off).
4. It fails the leakage audit (`kt_leakage.audit_causality`, `splits.assert_no_leakage`) or uses any UNSAFE feature.
5. A simpler rung is statistically indistinguishable (parsimony rule: choose the simpler model).
6. It cannot produce, for the policy, a per-KC mastery estimate **with uncertainty** (Transformer without an interpretable head).
7. Its gain disappears under the grader-error sensitivity analysis (C.1, rows (b)–(c)).

### C.5 What `kt_research` lacks for this plan [CODE vs PROPOSAL]

Present: BKT, DKT, Transformer variants, three split strategies with leakage assertions, AUC / accuracy / log-loss / RMSE ([CODE]). Missing [PROPOSAL]: base-rate, item-mean, two-sided Elo, ADF, PFA, Best-LR, LKT rungs; ECE / reliability / calibration slope / Brier decomposition; per-language and per-subgroup stratified reporting; learner-level paired bootstrap; a simulation generator with grader-error and missingness injection; schema v3 fields (`language`, `item_version`, `evidence_class`, `kc_set`). All pure-Python/offline, so they can be built and tested in R0 without learners or network.

---

## D. Adaptive-policy preparation [PROPOSAL]

### D.1 Objectives (in order of authority)

| Level | Objective | Status |
|---|---|---|
| Distal (the real goal) | Delayed, unaided performance on reserved isomorphic items of the same KC, per language (R-plan §8.1) | Not measurable now; needs certified isomorph pools per language and consented learners |
| Surrogates | Next first-attempt success; model-estimated mastery gain; short-delay retrieval success | **Guardrails only, never rewards**, until surrogacy is validated (R-plan §8.3; GR-12) |
| Operational (what the selector optimises meanwhile) | (1) predicted success in a target band [b_lo, b_hi] [POLICY; the shadow's 0.7 is a convention, [CODE] `shadow.py:37-41`]; (2) KC coverage; (3) review of KCs whose recency-adjusted mastery has decayed; (4) exposure balance | Heuristic; any change bumps the policy version (rule at [CODE] `hybrid_router.py:46-74`) |

### D.2 Constraints

**Hard (define the safe set U_t; never relaxed by exploration):**
- Item is servable and its version active; not BLOCKED / RETIRED (GR-124).
- The (item version, language) pair is eligible for the language the learner will use. Because the learner chooses the language at submit time today, the decision must either (a) fix the language at decision time (recommended: the learner's current language preference, recorded), or (b) restrict U_t to items eligible in every language the learner may use. Option (a) is proposed.
- Not in the reserved isomorph (delayed-test) pool.
- Not already solved (current hard exclusion, [CODE] `coding_views.py:304-306`), except scheduled reviews that are explicitly marked as such.
- Inside a difficulty guard band around the learner's estimate (|logit p̂ − logit b_target| ≤ g [POLICY]).
- Practice only: never graded coursework (R-plan §11.6).

**Soft (ordering penalties):** prerequisite readiness (B.7), cooldown after failure (24 h today, [CODE] `coding_views.py:200`), attempt count, recency, KC coverage.

**Learner-protection rules:** after k consecutive non-accepted attempts on one item [POLICY], move to an easier eligible item or offer a hint; after k' technical failures, surface the technical message (they are not knowledge, §A.4); never more than m consecutive "stretch" items.

### D.3 Decision logging and propensities (implementable at ε = 0, R2)

Every selection writes one `DECISION` event (extends Round 2.1 §12.3 `PolicyDecision` [PRIOR REPORT] and closes GR-167):

| Field | Content |
|---|---|
| `decision_id` | UUID, returned to the client in a signed token and echoed on `EXPOSURE`, `ATTEMPT`, `PROVIDER_FAILURE` (replaces the "latest open row" closure, E-F3) |
| Versions | `policy_version`, learner-model versions, calibration version, `q_matrix_version`, `cert_policy_version`, scheduler version, eligibility-rule version |
| Context snapshot | learner estimate(s) and variance per relevant KC; routing telemetry (avg acc, runs z, n); language preference; due-review flags |
| Candidate set | Every item considered (bounded, e.g. top 50 [POLICY]) with: eligibility per language, exclusion reason if excluded, p̂ and its variance, score under the current rule **and** under each pre-registered alternative rule, certification ref, version |
| Support set U_t | The safe, randomisable subset |
| Propensities | π(a \| x) for every a ∈ U_t, **computed and logged at decision time, never re-estimated**. At ε = 0: 1 for the chosen item, 0 otherwise |
| Randomisation | ε, RNG seed and draw (null at ε = 0) |
| Choice | chosen item version × language, reason code |
| Shadow choices | what each shadow policy would have chosen (the Glicko shadow already logs `ShadowObservation`, [CODE] `shadow.py:44-70`) |

Honest consequence: at ε = 0 these logs support **replay, auditing and shadow comparison**, but **no off-policy estimate** of any policy that would choose differently (no support; R-plan §11.1). Logging now is still necessary, because the context cannot be reconstructed later.

### D.4 Safe fallback

- The current deterministic P2.8a/P2.31 ordering ([CODE] `coding_views.py:318-379`) is the fallback for every failure: model unavailable, artifact version mismatch (the router already refuses non-v2 artifacts, [CODE] `hybrid_router.py:184-194`), stale model (trained before a pre-registered cut-off), empty U_t, or any exception in the new path.
- A feature flag (OFF by default, documented in `docs/FEATURE_FLAGS.md` style) arms any new policy; the kill switch returns to the fallback without a deploy.
- Fallback decisions are logged with reason `FALLBACK:<cause>`, and the data-quality report counts them.

### D.5 Shadow mode (before any learner sees a new policy)

Pattern already proven by `groups/shadow.py`: runs after the transaction commits, writes only its own tables, swallows its own failures, returns nothing to the caller. For a candidate policy P:
1. P computes its choice for every real decision and logs it in `DECISION.shadow_choices`.
2. Reports: agreement rate with production; distribution of predicted success of P's choices vs production's; KC coverage; how often P's choice lies outside the current safe set (must be 0).
3. **Calibration on served items only** (the model's p̂ for items production actually served) — the only outcome-based check possible in shadow mode, and biased by production's selection (stated in every report).
4. Exit criterion: ≥ T weeks [POLICY] and ≥ n decisions per language with zero safety violations, and a pre-registered calibration check passed.

### D.6 Later randomisation and evaluation (R4+, only when authorised; GR-40)

- **Restricted ε-randomisation** inside U_t: π(top-1) = 1 − ε + ε/|U_t|; π(u) = ε/|U_t| otherwise; |U_t| ≤ k_max; ε/|U_t| ≥ π_floor (R-plan §11.3) [POLICY]. Stratified by language.
- **Preferred design at small n: micro-randomised trials** of specific, well-defined decisions (review vs new item; target band 0.6 vs 0.8) with on-policy analysis (R-plan §11.5, §12.4), and within-learner randomisation of scheduling (E-L1) for retention questions.
- **Off-policy evaluation** (IPS, SNIPS, DR, with ESS and unsupported-fraction reporting; learner-clustered intervals; anytime-valid sequences if peeking) is secondary and evaluates *restricted* target policies only.
- Reward for evaluation: the distal outcome; surrogates only after validation.
- Disclosure: consent scope (c) "randomised selection"; practice-only; withdrawal without penalty.

---

## E. Research governance: stages R0–R5 [PROPOSAL, preserving the R-plan]

### E.1 Stage gates

| Stage | Scope | Entry criteria | Exit criteria (all required) | Depends on question pipeline |
|---|---|---|---|---|
| **R0 — Local preparation** (now) | Event-schema ADR and data dictionary; KC codebook v0 and tagging protocol; pre-registration drafts (model ladder C7/C8, grader reliability, KC reliability); simulation harness and model ladder in `kt_research`; public-dataset rehearsal if permitted; governance drafts (consent text, retention, key custody) | None beyond owner acknowledgement | Pre-registrations dated and hashed (OD-R5); simulation shows the ladder recovers known parameters and the leakage audits catch seeded leaks; KC codebook frozen after a calibration round; α pre-registered (GR-163) | None (works on synthetic data and draft items) |
| **R1 — Real-runtime grader reliability** | Judge0 certification per (question version × language × runtime); FA/FR families (R-plan §5) | Judge0 key working; campaign budget authorised (OD-R2); α and c pre-registered | Per-cell FA/FR bounds recorded for the R2 item pool in **each** of the five languages used; certification evidence append-only; runtime identities PINNED or MONITORED | **Hard dependency:** the 180-submission certification campaign and an FA/FR campaign; canonical serving decision (D6 keeps it OFF today) |
| **R2 — Consented logging, no randomisation** | `LearnerEvent` ledger, `DECISION` at ε = 0, consent records, pseudonymous export, DQ monitor, shadow policies | Ethics route identified (OD-R7); consent text approved (OD-R8); third-party data flows closed (GR-16/59/76/84/143); ledger and append-only guards deployed (authorised migration); **an eligibility path for evidence** (legacy verified-language items and/or owner decision on derived eligibility for canonical items, E-F9) | ≥ T weeks of logging with DQ checks green (provenance completeness ≥ x%, chain verification clean, outbox agreement 100%); descriptive reports only | Needs ≥ 1 eligible item pool per language actually offered; otherwise R2 runs per language as items become eligible |
| **R3 — Pilot** | Variance, ICC, attrition, abandonment; isomorph equivalence (GR-165); learner-model **descriptive** calibration; KC learning curves | Ethics approval; recruitment plan; reserved isomorph pool certified per language | Pilot ICC/variance with CIs; feasibility verdict; ladder comparison **descriptive** unless N ≥ N_min | Isomorph pools certified per language (R-plan §3.2 supply arithmetic) |
| **R4 — Within-learner randomisation** | ε > 0 inside U_t; MRT of defined decisions; E-L1 scheduling | GR-40 authorised (OD-R11); shadow-mode exit criteria met; sample size from R3; consent scope (c) | Pre-registered analyses run; harm guardrails never breached | Stable certified pool; no mid-study certification withdrawals without pre-registered handling |
| **R5 — Larger randomised studies** | Between-learner / cluster RCT (E-L2, E-L3) | Partners (OD-R14); powered from R3; ethics at each site | Pre-registered primary outcome analysed; only then may a learning claim (C14) be considered | Certified items in force for every language used, for the whole study |

### E.2 Critical path

Judge0 certification (R1) → eligible item supply per language → consented logging (R2) → pilot (R3). Nothing in C or D can produce SparkLM evidence before R2, and nothing comparative before roughly N_min learners. The event pipeline and the KC codebook are **off** the critical path and can be prepared in R0 so that R2 starts with complete records from its first event.

### E.3 What is permitted to be claimed at each stage

R0: only C0 engineering facts and C5 conditional simulation statements (R-plan §14). R1: C1/C2 per cell and language. R2: descriptive usage (C19) with small-cell care. R3: descriptive calibration (not C8). R4: C11–C13 for the pre-registered decisions only. R5: C14–C16 only if the pre-registered result supports them.

### E.4 Owner decisions this proposal adds (beyond R-plan OD-R1…R15)

| ID | Decision | Needed before |
|---|---|---|
| OD-E1 | Approve the `LearnerEvent` design (outbox in the submission transaction; append-only; hash chain; external anchors) | QP-G97 implementation |
| OD-E2 | Make the idempotency key mandatory for the first-party client | QP-G97 |
| OD-E3 | Primary prediction target = first evidence attempt per (learner, item version, language) | Ladder pre-registration (R0) |
| OD-E4 | Treatment of TLE / runtime errors in the primary analysis (proposed: excluded, with sensitivity analyses) | Ladder pre-registration |
| OD-E5 | KC model: adopt the three-layer C/L/A structure and the necessity tagging rule; name the second independent tagger | KC reliability round |
| OD-E6 | N_min learners below which model comparisons are descriptive only (proposed 30) | R2 |
| OD-E7 | Language fixed at decision time (D.2) | R2 policy logging |
| OD-E8 | Derived eligibility for canonical items (E-F9) — when, and under which certification policy, a canonical attempt may become knowledge evidence | R2 |
| OD-E9 | Whether the legacy Elo execution-time/memory multipliers (E-F1) stay in production; research never uses them | Any R2 analysis |
| OD-E10 | Withdrawal semantics: does withdrawing research consent remove past events from future extracts? | Consent text |

---

## F. Dependency and milestone plan (QP-G96+) [PROPOSAL; each item needs authorisation]

| Milestone | Content | Type | Depends on | Output |
|---|---|---|---|---|
| **QP-G96a** | Event-schema ADR + data dictionary (this document §A, refined); DQ-report specification; export-view specification | Docs only | Owner review of this proposal | ADR, dictionary |
| **QP-G96b** | Ladder pre-registration draft (C7/C8) incl. target, splits, metrics, N_min, rejection rules; KC-reliability pre-registration | Docs only | OD-E3, OD-E4, OD-E6 | Dated, hashed pre-registrations (OD-R5) |
| **QP-G96c** | `kt_research` additions: base-rate, item-mean, two-sided Elo, ADF, PFA, Best-LR, LKT rungs; calibration metrics; learner-level paired bootstrap; simulation generator with grader-error and provider-failure missingness; schema v3 | Offline code + tests (no Django, no network) | QP-G96b | Simulation report (parameter recovery; leakage-audit mutants) |
| **QP-G96d** | KC codebook v0 + calibration round + reliability round on draft items (human work; computation offline) | Human + offline | OD-E5, second tagger | κ / α per KC with CIs; frozen Q-matrix v1 (PROVISIONAL until items certified) |
| **QP-G97** | `LearnerEvent`, `ConsentRecord`, `EventAnchor` tables (one authorised migration), outbox writes in `apply_submission`, provider-failure mirror, onboarding `SELF_REPORT`, append-only triggers and grants, hash chain, `DECISION` at ε = 0 with `decision_id` round-trip; local tests only (FakeJudge0, PG 15 / 17.11) | Code + migration, local | OD-E1, OD-E2, OD-E7 | RED→GREEN tests; refusal-without-partial-state tests; no deploy |
| **QP-G98** | Read-only DQ monitor command; pseudonymous export command (HMAC key supplied by operator at run time, never stored); chain/anchor verifier | Code, local | QP-G97 | Reports on test DB |
| **QP-G99** | Shadow policy harness generalised from `shadow.py`; shadow comparison report | Code, local | QP-G97, a ladder rung chosen in simulation | Shadow report (on test DB) |
| Parallel, owner-led | Judge0 certification campaign; α pre-registration; consent/ethics route; third-party data-flow closures (GR-16/59/76/84/143); public-dataset permission | Owner | — | Unblocks R1/R2 |
| **Deploy gate** | Ledger + consent + DQ to production | Owner authorisation | R2 entry criteria (E.1) | Start of R2 |

Small fixes that need no research decision and could be folded into QP-G96a/QP-G97 if authorised: correct the doc drift in `kt_features.py` / `hybrid_router.py` about per-case results (E-F11); add a DB append-only guard on `groups_codesubmission` status and eligibility columns (E-F7), if the owner agrees. A grep of `groups/` and `learning/` production code (tests excluded) for `CodeSubmission` queryset `.update(`/`.delete(`, `submission.save`, and assignments to `.adaptive_eligible` found no row-updating writer [CODE, grep-level evidence only; dynamic paths and the admin were not audited]; account deletion still deletes rows via CASCADE (E-F12), which a guard would have to allow or the owner would have to redesign.

---

## G. Risks

| # | Risk | Effect | Mitigation in this proposal |
|---|---|---|---|
| G1 | No learners arrive in numbers | Every comparison stays descriptive | N_min rule; public-dataset rehearsal; partner search (OD-R14) |
| G2 | Certified supply stays tiny (GR-02, GR-48) | Policy has nothing to adapt over; KC coverage gaps per language | R1 on the critical path; per-language stratification; coverage reported per KC × language |
| G3 | Provider failures differ by language (MNAR) | Biased per-language estimates | `PROVIDER_FAILURE` events; per-language failure-rate monitoring; sensitivity analyses |
| G4 | KC model invalid or unreliable | KC mastery and prerequisites mislead the policy | Reliability gates; untagged/disputed handling; learning-curve checks; soft prerequisites |
| G5 | Outbox write adds latency or failure modes to Submit | Product regression | Same-transaction insert of one row; failure rolls back the submission (as idempotency completion already does) — must be load-tested; alternative is an after-commit write with a reconciliation job (weaker guarantee) |
| G6 | Hash chain gives false comfort | Tampering by a superuser undetected before the first anchor | Stated limit; external anchors; access separation |
| G7 | Erasure vs append-only conflict | Legal non-compliance or broken audit | Pseudonym tombstones; hashes exclude identity; owner legal check |
| G8 | Selection bias from learner-chosen language and topic | Per-language models describe self-selected learners | Language fixed at decision; `decision_id = NULL` marks self-selection; reported |
| G9 | Hints and agent help contaminate evidence | Overestimated mastery | `HINT` events; `hints_before`, `agent_assisted`; primary target can exclude assisted attempts [POLICY] |
| G10 | Researcher degrees of freedom (many [POLICY] values) | Post-hoc choices | Dated, hashed pre-registrations before data access |
| G11 | Legacy estimators keep running with known confounds (E-F1) | Learners see ratings driven by runtime speed | Owner decision OD-E9; research never inherits them |
| G12 | Complexity creep (Transformer pressure) | Effort spent where data cannot support it | Ladder rules; Transformer offline-only; rejection rule C.4.6 |

---

## H. Proposed register candidates (for the lead to number; not added by Agent E)

E-F1 … E-F13 (§2.4), plus:
- **E-R1** No research-grade event ledger: no explicit evidence class, decision link, consent scope, per-learner sequence or tamper evidence (this proposal §A).
- **E-R2** No validated KC model; topics are single-tag LeetCode categories (extends GR-13).
- **E-R3** `kt_research` lacks the baseline rungs (base rate, item mean, two-sided Elo, ADF, PFA, Best-LR, LKT) and calibration metrics required by the R-plan's own baseline list (R-plan §9).
- **E-R4** No N_min rule: nothing currently stops a model comparison on a handful of learners from being reported as a finding.

---

## I. IEEE REVIEWER ATTACK — hard critique of this proposal

1. **It is architecture without a user base.** The pipeline, Q-matrix, ladder and policy logging are designed for data that do not exist (5 learners, 0 eligible interactions). A reviewer will say the engineering cost is front-loaded against an unproven demand, and that the honest near-term output is "nothing can be learned yet". The proposal agrees, and cannot rebut it with evidence.
2. **The critical path is outside the proposal's control.** Judge0 certification, consent, ethics and partner recruitment gate everything; none is solved here. Canonical attempts are forced ineligible (S10), so even after certification the eligible stream depends on an owner decision (E-F9) not yet taken.
3. **The KC list is the author's opinion.** C01–C19 and the L-KCs are drafted by one agent from general knowledge, not derived from a curriculum standard, expert panel or data. Expert review may reshape it entirely; until then the "taxonomy" is a starting hypothesis. The necessity tagging rule depends on hidden suites whose adequacy is itself unmeasured (GR-33), so "fails a hidden case" is a moving target.
4. **Reliability targets are borrowed conventions.** α ≥ 0.80 / 0.667 are commonly cited thresholds, not derived from SparkLM decision costs; κ for rare KCs will have wide intervals with any feasible tagging budget, and a single-developer project may not find an independent second tagger at all.
5. **The first-attempt target discards information and may bias.** Excluding later attempts loses learning-within-item signal; first attempts on items chosen by an adaptive selector are not a random sample of difficulty, so model comparisons on logged data inherit the selector's bias (the classic "evaluation on policy-generated data" problem).
6. **Treating technical failures as non-evidence is a modelling choice with unknown bias.** Many runtime errors and TLEs in CS1 are knowledge errors (index bounds, missing base case, quadratic algorithm). The sensitivity analyses bracket, but do not remove, this bias — and its direction may differ by language (C segfaults vs Python exceptions).
7. **Language is confounded with everything.** Learners choose languages; runtimes, failure rates, item supply and certification differ by language; KCs are realised differently. "Per-language calibration" mixes language effects with who chose the language. Fixing the language at decision time records the confound; it does not remove it.
8. **The power arithmetic is illustrative and pessimistic at once.** σ_d, ρ, minority-event rates and EPV heuristics are [ASSUMPTION]s; EPV rules are contested in the prediction-model literature. Plausible alternatives move required N several-fold either way. A reviewer can fairly say the numbers decide nothing.
9. **Simulation can only find bugs, not validate models.** A ladder that recovers parameters from data generated by PFA/LKT will, unsurprisingly, favour PFA/LKT. Simulation results must never be cited as evidence for a model choice on real learners.
10. **The hash chain is weaker than it sounds.** Without anchoring outside the operator's control, a superuser can rewrite history; anchoring to an owner-held digest still trusts the owner. For a single-operator project the integrity guarantee is mostly against accidents, not against the person who would most want a good result.
11. **Consent and erasure semantics are unresolved.** Pseudonymous retention after erasure may or may not be lawful depending on jurisdiction; withdrawal of past events breaks reproducibility of earlier analyses; the proposal defers both to the owner, which a reviewer will read as an open ethical gap.
12. **Outbox-in-transaction couples research logging to the learner's Submit.** A bug in event construction now fails a learner's submission (by design, to keep them consistent). That trades product availability for data completeness; the trade has not been load-tested.
13. **Shadow-mode calibration is biased by construction.** It can only score items production chose; a new policy that prefers different items is evaluated where it does not act. The proposal states this but offers no correction before R4.
14. **OPE remains largely theoretical.** At ε = 0 there is no support; even after R4, restricted support sets evaluate restricted policies, and learner counts will make IPS/DR intervals wide. The proposal's real evaluation instrument is randomised on-policy trials, which require learners it does not have.
15. **Transformer exclusion may look like a foregone conclusion.** A reviewer could argue the ladder's rejection rules (practical margin, interpretable head) are tilted against deep models. The defence — parsimony and data scale — is reasonable but is itself a value judgement that should be pre-registered, not asserted.
16. **Grader error is handled with point values and sensitivity sweeps only.** A full joint model of learner knowledge and grader misclassification (with fa/fr uncertainty propagated, GR-166) is not designed here.
17. **Legacy confounds keep running.** The production Elo still multiplies gains by runtime speed (E-F1). Until the owner acts, every learner-facing rating SparkLM shows contains a measurable non-knowledge component, and any historical data generated under it cannot be used to validate the legacy rule.
18. **Citations unverified.** Every [STANDARD METHOD] named here (PFA, Best-LR, LKT, AFM, BKT, attention-based KT, Elo for education, HLR, Cohen/Fleiss κ, Krippendorff α, kappa paradox/PABAK, ECE, Brier decomposition, Platt/isotonic recalibration, EPV and prediction-model sample-size criteria, IPS/SNIPS/DR, MRTs) was named from general knowledge without network access. Each must be checked against its primary source before any publication (GR-25 pattern); a Consensus search needs the owner's sign-in.

**Bottom line.** The proposal makes later evidence *collectable and defensible*; it produces none. Today no learner-model, calibration, KC-validity, forgetting, policy or learning-gain claim is permitted. The next safe steps are documentation and offline simulation (QP-G96a–d), which need owner review but no production access; everything touching the database or learners waits for explicit authorisation.

**Awaiting owner authorisation. Nothing has been implemented.**

