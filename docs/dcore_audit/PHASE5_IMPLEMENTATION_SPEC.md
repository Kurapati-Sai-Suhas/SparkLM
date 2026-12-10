# D-core Phase 5: implementation specification

**Status: specification only.** Nothing here is implemented or activated. This is the smallest safe Phase 5 that connects the pieces built in Phases 0–4. Every activation stays **off** until the gates in `PHASE5_GATE_RUNBOOK.md` hold.

## 0. What exists today

| Piece | Where | State |
|---|---|---|
| Canonical model | `groups/canonical/` (types, comparators, kinds, constraints, spec, bindings, golden corpus) | pure; parity-tested locally in 5 languages, `io_stream` included |
| Versions and artifacts | `groups/question_versions.py`, models `QuestionVersion`, `Artifact`, `QuestionVersionArtifact` | legacy snapshots only; production has none (0055–0058 not applied) |
| Evidence tables | `CertificationEvidence`, `AdequacyReport`, `EducationalReview`, `OracleExecution.question_version/source_class/runtime_identity` | append-only; no writer for the first three |
| Derived trust | `groups/trust_derivation.py` (`derive`) | correct after the audit; **not wired** into serving or grading |
| Census | `groups/canonical_census.py` | read-only; 186 SAFE / 1,556 HUMAN_REVIEW / 38 UNSUPPORTED / 1,146 QUARANTINE |

**Serving and grading still use the legacy representation:**
- `coding_views._servable_questions()` picks what is served.
- `NextProblemView` returns `question.boilerplate_code` (`coding_views.py`, around line 972).
- `CodeRunView` and `CodeSubmitView` call `GradingService(runner=_run_on_judge0).grade(question, …)` (`services.py:402`).
- `ProgressionService.apply_submission` decides learning eligibility with `question.adaptive_eligible_for(language)` (`services.py:727`).
- Oracle runs come from `oracle_pipeline.run_question` → `provenance.record_execution`.

## 1. The connections, in dependency order

### 1.1 Type confirmation: `TypeConfirmation` (new, append-only)

The human gate that the legacy → canonical conversion requires (runbook §7).

| Field | Notes |
|---|---|
| `question` | PROTECT |
| `legacy_digest` | the legacy manifest digest confirmed against |
| `position` | `param:<name>` or `return` |
| `confirmed_type` | canonical DSL, validated by `types.parse_type` |
| `evidence` | JSON frozen from the census report |
| `decision` | CONFIRM / CORRECT / ESCALATE |
| `reviewer` | user, PROTECT |
| `second_reviewer` | nullable |
| `reason` | free text |
| `created_at` | |

- **Database:** append-only trigger (`groups_dcore_append_only`).
- **CHECK:** `second_reviewer` is required when `evidence.requires_second` is true. That flag is set when the confirmed width differs from the starters', or the statement bound exceeds them.
- **Command:** `confirm_types --question N` (dry-run by default). It writes only this table, using role `learnlm_typeconfirm_rw` (`INSERT` only).

### 1.2 Legacy → ProblemSpec adapter

`groups/canonical/legacy_adapter.py` (pure) plus the command `canonicalize_question` (dry-run by default).

**Input:**
- the question;
- its census report (`canonical_census.assess`);
- `TypeConfirmation` rows whose `legacy_digest` equals the question's **current** legacy digest;
- an explicit limits decision. The legacy questions have none; production's 5 s / 256000 KB are provider defaults, never the problem's limit.

**It refuses unless:**
- the census class is SAFELY_CONVERTIBLE or HUMAN_REVIEW_REQUIRED;
- **every** ambiguity has a confirmation or a recorded decision;
- the census class is not QUARANTINE or UNSUPPORTED.

SAFE alone never converts: it still needs CONFIRM rows for every typed position.

**Output:**
- a `ProblemSpec`. Cases come from the contract language's binding (the census `_case_values`), never re-parsed differently;
- the comparator is `exact`, unless a COMPARATOR_DECISION record says otherwise;
- the statement narrative is the legacy content, verbatim.

`spec.validate()` must be empty, otherwise refuse.

### 1.3 Canonical version writer

`question_versions.record_canonical(question, spec, *, created_by, using)`:
- **Transaction:** one `transaction.atomic`, with `pg_advisory_xact_lock(47031, question.pk)`, the same namespace as `snapshot_legacy`.
- **Version:** creates a **PIPELINE** `QuestionVersion` whose parent is the latest version. A legacy snapshot is taken first, inside the same transaction, if the content changed. This makes "conversion = new version" structural.
- **Artifacts:**
  - `problem_spec`;
  - `starter:<lang>` and `harness:<lang>` from `bindings.generate`, for each SUPPORTED language;
  - the generator digest (`bindings.generator_digest()`) in the manifest.
- **Change class:** comes from `change_impact.classify` against the parent (CANONICAL, plus LANGUAGE_BINDING for C/C++).
- **Idempotency and database guards:** idempotent on the manifest digest. The 0058 lineage and manifest-completeness triggers already enforce the shape.
- **Role:** `learnlm_version_rw` (runbook §3).
- **Production gate:** refuses production until the role probe passes. Today it refuses production outright.

### 1.4 Served version: `VersionActivation` (new, append-only)

The contract's `Question.current_version` pointer, implemented as an append-only log instead of a mutable column:

| Field | Notes |
|---|---|
| `question` | |
| `version` | nullable; NULL means "serve legacy" |
| `activated_by` | |
| `reason` | |
| `created_at` | |

- **Served version:** the latest row for the question. No row means legacy.
- **Activation command:** `activate_version --question N --version V`.
  - It locks the question (advisory lock plus `select_for_update`).
  - It refuses unless the version belongs to the question and its spec validates.
  - It refuses a version with no SUPPORTED language.
  - For a trusted question, it refuses unless `--accept-eligibility-change` is given (§3).
- **Rollback:** a new row pointing to NULL or to an earlier version. Nothing is deleted.

### 1.5 Per-language support and certification

- **Support:** `spec.language_support()`, which already exists.
- **Certification:** `trust_derivation.language_certification`, which already exists and is keyed to the current harness, generator and runtime.
- **New command `certify_language --version V --language L`:**
  - runs the round-trip probe per case, a negative probe and the starter compile on the **grading runtime**;
  - writes `CertificationEvidence` with the runtime identity, harness digest and generator digest;
  - uses role `learnlm_certify_rw` (`INSERT` only);
  - **needs Judge0 capacity** (EXTERNAL CAPACITY);
  - locally, it can run against the local toolchains only into a **test database** for tests. It never writes evidence from local runs to production (local evidence is adapter evidence).

### 1.6 Canonical correctness (Oracle on canonical versions)

`oracle_pipeline.run_question` gains a canonical branch for a version with a spec:
- the reference is wrapped by the generated harness of its language;
- each case is encoded with `kind.encode_input`;
- the result is decoded with `graded_type.decode` and compared typed;
- the run is recorded with `question_version`, `runtime_identity`, `source_class` and a **case id**.

**Migration 0059:**
- adds `OracleExecution.case_id` (varchar, nullable for legacy rows);
- adds `case_id` to the OracleExecution append-only trigger (v4).

Today derived correctness can't match runs to cases (`case_id` is None), so it stays UNVERIFIED. That is fail-closed and intentional.

A second source class (B, P, M or C) needs its own reviewed implementation per question. Class L never counts.

`AdequacyReport` is produced by the mutation gate **through the declared comparator** under the calibrated policy (runbook §6).

### 1.7 Serving and grading

All behind flags that are **off** by default:
- `DCORE_CANONICAL_SERVING`
- `DCORE_DERIVED_ELIGIBILITY`
- `DCORE_REQUIRE_CERTIFIED_LANGUAGE`

| Call site | Change |
|---|---|
| `NextProblemView` | With serving on and an active version: return that version's generated starter per offered language. Offered = SUPPORTED, and also CERTIFIED when the certified-language flag is on (owner decision H4). Otherwise unchanged (`boilerplate_code`). |
| `CodeRunView`, `CodeSubmitView` | Resolve the served version **once per request**, then dispatch to a new `CanonicalGradingService`. It uses the generated harness, canonical stdin, typed or io comparator and the same `execution_status` classification. Legacy questions keep `GradingService`. |
| `ProgressionService.apply_submission` | Records `question_version` = the version actually used. Eligibility: canonical-served → `td.derive(version, language).adaptive_eligibility == ELIGIBLE` **and** the flag is on, else False; legacy-served → `adaptive_eligible_for`, unchanged. |
| `agent/tools.py` | Same dispatch as Submit (one grading path). |
| `_servable_questions()` | Unchanged. Serving and trust stay separate decisions. |

**Refusal and abstention:**
- A canonical version whose spec no longer validates, a binding refused by `bindings.generate`, or an unsupported language: **refused**, 409 with a reason, and nothing persisted.
- Missing or stale evidence (no runtime observation within 24 h, a different generator, uncertified, uncalibrated policy): the learner can still **practise**, but **no learning event** is produced (`adaptive_eligible=False`, frozen on the row).
- A provider fault is a 503, as today.

## 2. Transactions and concurrency

- **Version creation:** per-question advisory lock, the `unique(question, number)` constraint, and 0058's lineage, completeness and cross-link triggers.
- **Activation vs. submission:** a submission reads the active version once and records it. An activation landing mid-request changes later requests only. The row says exactly which version graded it (R2).
- **Certification vs. Oracle:** a run counts only if its binding was certified on its runtime **before** it ran (`_binding_certified_before`, T6).
- **Idempotency:** submission keys and snapshots are unchanged. `record_canonical` and `certify_language` are idempotent on their digests.

## 3. The six legacy trusted questions

**Never silently inherited.** Q1436, q1940, q1974, q2057, q2290 and q3309 stay on the legacy path, with the legacy predicate, until they are requalified (runbook §9).

Activating a canonical version for one of them requires its derived eligibility to be ELIGIBLE. Otherwise `activate_version` needs `--accept-eligibility-change`, an explicit owner decision that its submissions stop teaching the learner model.

The legacy `trust_state` stays on the row as history. It is ignored for canonical-served submissions.

## 4. Version invalidation

Derived on read. Nothing is mass-rewritten.
- A new version's evidence starts empty. Rollback evidence isn't inherited either (tested).
- A generator change stales every certification (F9).
- A runtime change produces a new identity, so the language is no longer certified on it (E2, tested).
- `change_impact.actions` names, per change class, what must be re-earned: RETEST, REVIEW or INVALIDATE.

## 5. Security boundaries

- **One writer per evidence table**, enforced in CI (`EVIDENCE_WRITERS`), with an `INSERT`-only database role each.
- **Learner-visible:** only the generated starter and the statement.
- **Never in any response:** the spec's hidden cases, harnesses, references and artifacts.
- **The trusted-content trigger (F1) stays.** Canonical conversion never edits legacy columns; it only adds versions.

## 6. Migrations

**0059:**
- `TypeConfirmation`
- `VersionActivation`
- `OracleExecution.case_id`, with Oracle trigger v4
- append-only triggers on the new tables

All additive. Same release procedure as runbook §2.

## 7. Tests to add

- adapter refusals: every census class and ambiguity code without a confirmation;
- a confirmation invalidated by a content change;
- `record_canonical` lineage, idempotency, concurrency, and the 0058 guards;
- activation and rollback;
- refusal to activate for trusted questions without the flag;
- canonical grading per kind and comparator, with mocked runners and with local toolchains (parity);
- dispatch by the served version; the version recorded on the submission;
- eligibility off when the flag is off, when evidence is missing, stale or uncalibrated, or when the runtime is UNKNOWN;
- Oracle canonical runs with case ids, and T6 ordering;
- `certify_language` against a fake provider;
- the writer-scan registry entries for the new writers.

## 8. Local now vs. gated

| Can be built and tested locally | Must stay disabled until gates pass |
|---|---|
| Adapter, `TypeConfirmation`, `VersionActivation`, `record_canonical`, `CanonicalGradingService`, dispatch behind flags, migration 0059, `certify_language` against fake or local runners, all tests | Every production write (versions, confirmations, activations, evidence); flags `DCORE_*` in production; `certify_language` and the canonical Oracle against Judge0 (capacity); the calibrated policy (pilot); activation of any question; the C/C++ binding switch (owner decision) |
