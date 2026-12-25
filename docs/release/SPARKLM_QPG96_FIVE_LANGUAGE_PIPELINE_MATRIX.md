# SparkLM QP-G96 — five-language canonical pipeline matrix

QP-G96 Agent P, 2026-12-24. Worktree `wt-qpg96` (base `2189221`), local only.
Nothing here was run against Judge0, Neon or production.

## How to read this

Every cell carries ONE evidence label (COMMON_RULES):

- **TESTED LOCALLY**: real commands on a local PostgreSQL test database, executed with this machine's toolchains through the labelled local stand-in runtime (`local-standin`, assurance UNKNOWN). Owner decision D3: stand-in evidence never promotes, publishes or makes anything eligible.
- **MOCKED**: the same commands against **FakeJudge0** (`test_qpg91_judge0_fake`), an in-process double of the Judge0 HTTP API. It executes each submission with the same local toolchains and registers as the "configured runtime". `requests` is a tripwire, so no network call is possible. MOCKED proves the code paths, not the real runtime.
- **LIVE JUDGE0**: the authorised canary on the LOCAL, NON-PRODUCTION database `learnlm_g95_canary` (loopback PostgreSQL 15.4, port 5432) against `judge0-ce.p.rapidapi.com` (Judge0 1.14.0). It is **not production certification** and makes no production question eligible. Agent P checked it with read-only queries only (session `default_transaction_read_only=on`; script `scratchpad/g96/p_scripts/canary_readonly.py`). The lead reports 220 billed submissions for the campaign.
- **NOT RUN**: no evidence of any kind.

Local toolchains (QP-G90 record): Python 3.12.10, Node 24.15, JDK 21 (`--release 13`), GCC/G++ 16.1 MinGW. Judge0's recorded profile is Python 3.11.2, Node 12.14, OpenJDK 13 and GCC 9.2 on Linux. A local pass therefore says nothing about Judge0's compilers.

Servers: PostgreSQL 15.4 (port 5432) and exact 17.11 (port 5434). The run totals are in the "Runs" section.

## The matrix

`L` is the language. "lifecycle[L]" means `groups/test_qpg96_pipeline_lifecycle.py::test_five_language_lifecycle_to_serving_on_the_mocked_runtime[L]`.

| Stage | Python | JavaScript | Java | C | C++ | Tests (all parametrized over the five unless noted) |
|---|---|---|---|---|---|---|
| **Authoring** (spec, `version_record_canonical`, refusals) | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | `test_qpg90_canonical_lifecycle::test_record_canonical_writes_a_pipeline_version`, `::test_record_canonical_refuses_an_invalid_spec`, `::test_record_canonical_refuses_a_question_with_a_legacy_suite`; `test_qpg96_pipeline_versions::test_gr182_*` (trusted question refused, under the lock) |
| **Versioning + binding generation** (starter and harness per language, generator digests) | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | TESTED LOCALLY | `test_qpg90_canonical_lifecycle::test_record_canonical_writes_a_pipeline_version` (all five bindings in one manifest), `::test_a_language_module_edit_stales_only_that_language`, `::test_a_cpp_only_binding_change_recertifies_only_cpp`; lifecycle[L] (`reference_language` = L) |
| **Execution** (compile + run the harness per case) | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | stand-in: `test_qpg90_canonical_lifecycle::test_certified_on_the_labelled_standin[L]`; mocked: `test_qpg91_judge0_certify::test_five_language_matrix_on_the_mocked_judge0[L]`, `test_qpg94_canary::test_the_canary_certifies_on_the_standin_and_the_mocked_judge0[L]`, lifecycle[L] (Oracle: 2 runs per case, all SUCCESS) |
| **Grading** (canonical comparator; Submit through the certified binding) | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | quality gate (both mutants KILLED): `test_qpg91_canonical_chain::test_canonical_chain_reaches_approval_on_the_standin[L]`, lifecycle[L]; learner Submit with the serving flag ON in the test: reference `accepted`, wrong answer `wrong_answer`, lifecycle[L] (the provider is the local toolchain, labelled TESTED LOCALLY) |
| **Reference parity** (`LANGUAGE_REFERENCE` probe; certification requires an approved, active reference in L) | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | TESTED LOCALLY + MOCKED | probe set asserted in `test_certified_on_the_labelled_standin[L]`; refusal without a reference (Python only): `test_qpg90_canonical_lifecycle::test_certification_requires_a_reference_in_that_language`; replaced reference makes it stale (Python only): `test_qpg91_canonical_chain::test_oracle_refused_with_a_missing_or_stale_reference` |
| **Certification** (cert-policy-1 header + probes) | MOCKED + **LIVE JUDGE0** (PASS, Python 3.11.2, id 92) | MOCKED + **LIVE JUDGE0** (PASS, Node.js 12.14.0, id 63) | MOCKED + **LIVE JUDGE0** (PASS, OpenJDK 13.0.1, id 62) | MOCKED + **LIVE JUDGE0** (PASS, GCC 9.2.0, id 50) | MOCKED + **LIVE JUDGE0** (PASS, G++ 9.2.0, id 54) | `test_five_language_matrix_on_the_mocked_judge0[L]`, lifecycle[L] (PASS on a non-stand-in identity of language L). Failure: `test_qpg96_pipeline_lifecycle::test_a_failed_certification_never_reaches_eligibility_or_serving[java,c]`, `test_qpg90_canonical_lifecycle::test_a_vacuous_suite_fails_the_negative_probe[java,c,cpp]` |
| **Activation eligibility** (technical review, educational review, three-person approval, `activate_version`, promotion) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | lifecycle[L]: reviewer, educator and approver are three distinct staff, none of them the author; not eligible after recording, evidence, approval, activation or promotion (only `NOT_PUBLISHED` remains after promotion). Stand-in chain to approval: `test_canonical_chain_reaches_approval_on_the_standin[L]` (TESTED LOCALLY; promotion refused, D3) |
| **Serving eligibility** (`canonical_language_eligibility`; serving flag OFF withheld, ON only L) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | MOCKED (live: NOT RUN) | lifecycle[L]: eligible only after publication; the other four languages are never eligible; flag OFF: `canonical_serving_disabled` and Submit 409; flag ON (in the test only, D6): `eligible_languages == [L]`, the other four `language_not_certified`, NextProblem offers only L, Submit in another language 409 `language_not_available`; submissions practice-only (`adaptive_eligible=False`) |

**Summary.** On the MOCKED configured runtime, every language reaches every stage, up to serving in the test.

**LIVE JUDGE0 (local canary DB, not production).** All five languages passed certification on canonical version 2 of canary question 1000000. The headers are dated 2026-12-19 (Python, JavaScript, Java) and 2026-12-24 (C, C++). Each runtime identity is `judge0-rapidapi` on `judge0-ce.p.rapidapi.com`, assurance MONITORED (not PINNED).

Live execution and grading went further only for the reference language, Python: 24/24 Oracle executions SUCCESS (2 per case), and quality run 1 PASS with 5 mutants.

The live chain stops there. The canary database holds no technical review, no educational review, no approval, no activation and no promotion. The question is still DRAFT/UNVERIFIED. So live activation eligibility and live serving eligibility are **NOT RUN** in every language. For JavaScript, Java, C and C++, live Oracle and live quality gate are NOT RUN; they were not the reference language.

Production holds no canonical question, and `SPARKLM_CANONICAL_SERVING` stays OFF (D6).

## Cross-language guarantees (QP-G96 additions)

| Guarantee | Label | Tests |
|---|---|---|
| A changed version keeps neither a stale certification nor the approval. A suite change is not certified. An editorial-only change reuses the content-addressed certification by design, but never the approval, so it is not eligible. The old version stops being current. Serving withholds until v2 is re-approved. | MOCKED (Python) | `test_qpg96_pipeline_lifecycle::test_a_changed_version_keeps_no_stale_approval_or_certification[suite,editorial]`; also `test_qpg91_canonical_chain::test_stale_version_and_changed_suite_are_refused`, `::test_m03_m05_eligibility_names_the_standin_and_a_superseded_version` |
| A trusted question takes no new version until it is demoted. Recording is re-checked under the question lock (GR-182). | TESTED LOCALLY + MOCKED (two connections) | `test_qpg96_pipeline_versions::test_gr182_race_a_version_recorded_during_promotion_is_refused`, `::test_gr182_race_promotion_waits_for_a_version_being_recorded`, `::test_gr182_trust_landing_mid_record_is_seen_and_nothing_written[*]` |
| A failed certification never reaches eligibility or serving. Activation is content-only by design: it may make the failed version current, and that version is then withheld. | MOCKED (Java, C) | `test_a_failed_certification_never_reaches_eligibility_or_serving[java,c]` |
| A rejected record never reaches eligibility. A post-publication educational REJECT or REVISE withdraws canonical eligibility and serving at once (GR-137: the legacy predicate is not withdrawn). A technical REJECT after approval blocks promotion. | MOCKED (Python) | `test_a_post_publication_objection_withdraws_eligibility_and_serving[reject,revise]`, `test_a_technical_reject_after_approval_blocks_promotion`; existing: `test_qpg91_canonical_chain::test_an_educational_objection_blocks_approval`, `::test_a_technical_reject_blocks_and_is_not_outvoted`, `test_qpg95_gr154_race::*` |
| An incomplete record never reaches eligibility. A provider failure mid-run records nothing. An incomplete campaign is never approved. | MOCKED / TESTED LOCALLY (Python) | `test_qpg91_judge0_certify::test_a_provider_failure_mid_run_records_nothing`, `test_qpg91_canonical_chain::test_an_incomplete_campaign_is_never_approved`, `::test_e02_a_provider_failure_mid_campaign_records_nothing`, `test_an_incomplete_rubric_blocks_approval` |
| An expired runtime observation (outside `MONITOR_WINDOW`) withdraws eligibility (`ASSURANCE_UNKNOWN`) and serving. | MOCKED (Python) | `test_an_expired_runtime_observation_withdraws_eligibility_and_serving` |
| Certification is bound to version + language + grader identity + suite + runtime. Each of these breaks it: another language (`NO_RUNTIME`), another runtime identity (`NO_CERTIFICATION`), the stand-in, a grader change (`STALE_CERTIFICATION`), a binding-generator change (`STALE_CERTIFICATION`), a changed suite (`NO_CERTIFICATION`). | MOCKED (Python) | `test_certification_binds_version_language_grader_suite_and_runtime`; also `test_qpg90_canonical_lifecycle::test_a_generator_change_stales_only_that_language`, `test_qpg91_canonical_chain::test_m02_evidence_on_a_non_configured_runtime_never_promotes` |
| GR-188: at serve time the stored harness is compared with the generator output, through the shared predicate (`certification.binding_problems`). If they differ, the language is withdrawn (`certification_stale`). | MOCKED (Python) | `test_qpg96_pipeline_lifecycle::test_gr188_serving_rederives_the_stored_harness_against_the_generator` |
| Serving never exposes an uncertified language: flag OFF withholds everything, and flag ON offers only eligible languages. | MOCKED (all five) + wiring tests | lifecycle[L]; `test_qpg91_serving_paths::*`, `test_qpg94_serving_filters::*`, `test_qpg91_serving_paths::test_the_real_predicate_never_serves_stand_in_certification` |

## Runs (Agent P, 2026-12-24/25)

All runs used Agent P's own disposable local test databases (`test_learnlm_g96_p*`).

| Server | Run | Result |
|---|---|---|
| PG 15.4 (5432) | `test_qpg96_pipeline_versions.py` + `test_qpg96_pipeline_lifecycle.py` | 33 passed + 1 strict xfail. The xfail has since been turned into a passing regression test. The GR-188 test was added later and passed separately. |
| PG 15.4 | Affected existing suites: `test_qpg95_gr154_race`, `test_question_versions`, `test_qpg95_writer_gates`, `test_qpg94_activation`, `test_qpg91_canonical_chain`, `test_qpg94_grants_canonical`, `test_qpg94_canary`, `test_qpg89_integration`, `test_qpg86b_legacy_reseed_retired`, `test_qpg90_operator_identity`, `test_qpg94_identity_production` | 422 passed, 1 failed. The failure was a pre-existing, order-dependent `test_qpg89_integration` test. It is fixed (see below). |
| PG 15.4 | After the GR-200 list fix and the qpg89 fix: grants and validation suites, `test_qpg95_ledger_access`, `test_qpg95_review_fixes`, `test_qpg94_review_fixes`, `test_qpg89_integration`, `test_qpg96_pipeline_versions` | 117 passed |
| PG 15.4 | `test_qpg94_grants_canonical`, `test_qpg94_identity_production`, `test_qpg95_writer_gates` | 90 passed |
| PG 15.4 | `test_qpg94_canary` then `test_qpg89_integration` (the order that used to fail) | 28 passed |
| PG 17.11 (5434) | Both new files, `test_qpg95_gr154_race`, `test_question_versions`, `test_qpg95_writer_gates`, `test_qpg94_activation`, `test_qpg90_canonical_lifecycle`, `test_qpg91_canonical_chain` | 184 passed + 1 strict xfail (before the conversion) |
| PG 17.11 | `test_qpg94_canary` then `test_qpg89_integration`, the grants suites, `test_qpg96_pipeline_versions`, the GR-188 test | 178 passed |
| PG 15.4 | RED: the new tests run against the QP-G95 (HEAD) modules, swapped in by a plugin with no worktree change | 8 failed, as intended: both GR-182 wordings, both mid-record re-checks, the re-check structure, GR-199, and both races |

Observed waits, the same on both servers. The recorder waits on `('transactionid', 'SET', 'transactionid', 'ShareLock')` behind a held promotion. Promotion's FOR UPDATE waits on `('transactionid', 'SELECT', ...)` behind a recorder that has passed its re-check.

## Open items carried by this matrix

- **LIVE JUDGE0 covers certification only** (plus Python's Oracle and quality gate), on a local canary database. Approval, activation, promotion, publication, eligibility and serving were never exercised live, and nothing is production evidence.
- The local toolchains are newer than Judge0's. The live canary certified the same generated bindings on Judge0's own compilers, but only for the canary spec, a single `function` signature (`list<int32>`, `int32` -> `int32`). Other kinds and types are covered locally or MOCKED only.
- The failed-certification path is exercised for Java and C only. On the all-zero suite, the Python probe stub does not produce the vacuous verdict (certification PASS). This matches QP-G90, whose negative-probe test is also java/c/cpp only.
- The change, expiry, rejection and binding guarantees are shown for Python, plus Java and C for failure. The code paths are language-agnostic (content-addressed headers keyed by language). They are not re-run per language.
- The serving flag ON is a test-only state (D6). Submissions graded there stay practice-only (`adaptive_eligible=False`, GR-192).
