# QP-G96 Agent L report (learner-model contamination: GR-190/192/193/194)

Status: DONE (2026-12-24)

## Recon (done)
- `groups/engines/elo_engine.py:33-79` `calculate_new_rating(user_rating, question_difficulty, is_correct, execution_time_ms=None, memory_used_kb=None)`: correct-answer gain multiplied by time (x1.5 <60 ms, x0.5 >250 ms) and memory (x1.2 <30000 KB, x0.8 >55000 KB); clamp [0, 50].
- Callers of `calculate_new_rating` (production): `groups/services.py:975` (passes first-case `exec_time`/`mem_used` from `first_case_stats`, :853, :491-493) and `groups/hybrid_router.py:500` (positional, no time/memory -> multipliers already 1.0). No management command / agent tool calls it. No test pins the multipliers (grep `calculate_new_rating|time_multiplier|Blazing` in tests: none).
- `kt_features.py:92` rules `execution_time_ms` "EXCLUDE — UNSAFE AS A PROXY" -> production Elo contradicted it (GR-190).
- Owner instruction 2026-12 (this phase) settles OD-E9: multipliers removed.

## GR-190 (done, TESTED LOCALLY on PG15 so far)
- NEW `groups/test_qpg96_elo_runtime_independence.py` (17 tests). RED before fix: 8 failed / 9 passed (engine grid x4 correct cases, fast-vs-slow pair, insight, static call-site guard, service pair[True]). GREEN after fix: 17 passed.
- `elo_engine.py`: `execution_time_ms`/`memory_used_kb` kept in the signature (defaults None) but `del`-ed and ignored; multipliers and runtime insights removed; correct insight now "✅ Solution Accepted! All hidden test cases passed."; clamp [0,50] unchanged (gain now <= K=32).
- `services.py` Elo call site (~:975): no longer passes `execution_time_ms`/`memory_used_kb`; `exec_time`/`mem_used` still stored on CodeSubmission (provenance).
- `hybrid_router.py:500` caller unchanged (never passed runtime -> behaviour identical).
- Existing tests changed: NONE needed (no test pinned the multipliers).
- README.md Elo claims (lines 6, 17, 25, 378, Elo section) corrected to correctness-only.
- Finding L-F1 (not fixed, not my file): `TensorBuilder` + `coding_views._compute_xai` show learners "Time Complexity"/"Space Complexity" radar scores and a FACTOR_TIPS coaching line derived from mean Judge0 execution time/memory of the last 5 eligible accepted submissions. Display/coaching only (does not move Elo/mastery/selection), but it presents runtime as a learner attribute -> QP-G97 / owner.

## GR-192 (done, TESTED LOCALLY PG15)
- S10 verified: `services.py:897-901` forces adaptive_eligible=False when `canonical is not None`. Existing tests checked only the flag (agent path, trusted question) and Elo on an UNVERIFIED question (view path) -> override's consequences were not isolated.
- NEW `groups/test_qpg96_elo_canonical_exclusion.py` (6 tests): trusted question + stub Serving -> Elo, SM-2/HLR, accuracy, reviews, last_practiced, RecommendationLog closure, routing telemetry, TensorBuilder, Glicko shadow, recompute_mastery, SM-2 look-back all unmoved; positive control (canonical=None, i.e. the mutant behaviour of deleting the override) moves each. 6/6 pass. IRT: no submission writer exists (only onboarding).
- Design unchanged.

## GR-193/194 wording (done)
- No code/API/admin string claims validated KCs or learning gains (grep). Fixed: `kt_features.py` topic_id note (now says NOT validated KCs), `kt_dataset/adapters.py` has_concepts comment, README §6 onboarding/IRT (was false: claimed rating calibration and per-submission latent updates), README Elo claims, `kt_features.py` partial_credit + `hybrid_router.py` docstring (E-F11 drift).
- Open, not mine: onboarding API message "IRT Theta calibrated to X" (`coding_views.py:1669`) overclaims a self-report; `docs/SparkLM_SRS_v2.docx` (binary) may still describe multipliers.

## Suites (TESTED LOCALLY)
Targets (30 files): groups/test_qpg96_elo_runtime_independence.py groups/test_qpg96_elo_canonical_exclusion.py groups/test_coding_views.py groups/test_coding_loop_smoke.py groups/test_concurrency.py groups/test_trust_boundary.py groups/test_multilingual_gate.py groups/test_routing_hygiene.py groups/test_routing_readiness.py groups/test_shadow_adaptive.py groups/test_verdict_classification.py groups/test_qpg91_serving_paths.py groups/test_kt_readiness.py groups/test_agent.py groups/test_agent_integration.py groups/test_judge_secrecy.py groups/test_recompute_mastery.py groups/test_gr83_evidence_hygiene.py groups/test_learning_signal_hygiene.py groups/test_glicko_history.py groups/test_language_aware_trust.py groups/test_submission_idempotency.py groups/test_provider_failure_handling.py groups/test_qpg89_integration.py groups/test_qpg90_exec_training_parity.py groups/test_question_writer_guard.py groups/tests.py kt_dataset/test_kt_dataset.py groups/test_execution_identity.py groups/test_dcore_observability.py
- PG15 5432 (test_learnlm_g96_l15): 1119 passed, 0 failed. Log: scratchpad/g96/agents/L_pg15.log
- exact PG17.11 5434 postgres:17.11 (test_learnlm_g96_l17): 1119 passed, 0 failed. Log: scratchpad/g96/agents/L_pg1711.log
- Full suite NOT RUN (lead's gate).

## Files touched
- MOD backend/LearnLM/groups/engines/elo_engine.py; groups/services.py (Elo call site only, +4/-2); groups/kt_features.py (wording); groups/hybrid_router.py (docstring, E-F11); kt_dataset/adapters.py (comment); README.md (Elo + onboarding/IRT claims)
- NEW (git add -N, CRLF): groups/test_qpg96_elo_runtime_independence.py, groups/test_qpg96_elo_canonical_exclusion.py, docs/release/SPARKLM_QPG96_LEARNER_DATA_BOUNDARIES.md
- Note: kt_features.py, hybrid_router.py, README.md, adapters.py were outside the listed ownership; edits are wording-only (task 3 / E-F11). Lead may revert if another agent owns them.
