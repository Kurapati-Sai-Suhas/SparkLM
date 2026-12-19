# SparkLM QP-G94 — Research Validation Plan (Agent F, research methodologist)

> **Status note (QP-G95, 2026-12-18):** GR-143 references updated: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.

**Date:** 2026-12-12. **Author role:** Agent F (research methodologist), QP-G94.
**Status of this document:** a PLAN. It is **non-blocking**: it does **not** gate the 18 December engineering decision, and no engineering milestone should wait for it.
**Inputs read (read-only):** `reports/qpg93/register_final.md` (GR-01..GR-154); `reports/qpg91/SPARKLM_QPG91_G92_INTEGRATED_ENGINEERING_REPORT.md` §1, §8, §18; `LearnLM/docs/research/SPARKLM_RESEARCH_ROUND21_REPORT.md` §5–§8, §12, §15, §17; `SPARKLM_RESEARCH_ROUND2_REPORT.md` §8.E, §13.3.
**What was not done:** no code or repository file was edited; no network call was made (so no Consensus search and no new literature retrieval); no `.env` file was read; no production database was queried.

### Labels used in this document

| Label | Meaning |
|---|---|
| **[REGISTER]** | Stated in the QP-G93 register (GR id given) |
| **[PRIOR REPORT]** | Stated in an earlier SparkLM research or engineering report (section given) |
| **[STANDARD METHOD]** | A textbook statistical method, named from general knowledge. **Not re-verified in this unit** (no network). Its citation must be checked before any publication (see GR-25). |
| **[ASSUMPTION]** | An unverified premise or invented planning input. **Every number marked [ASSUMPTION] is made up for illustration and is not a measurement.** |
| **[POLICY]** | A value the owner must choose; this plan does not choose it |
| **[WORKED EXAMPLE]** | Arithmetic applied to [ASSUMPTION] inputs to show how a formula behaves. **Not a result.** |
| **[OWNER]** | Needs an owner decision |

---

## 0. Plain statement of the evidence position (read this first)

1. **There is no learner data.** GR-01 [REGISTER]: 5 learners and **0 eligible interactions**. No learner-model, policy, calibration or learning-outcome quantity has ever been estimated on SparkLM data.
2. **There is almost no trusted item supply.** GR-02 [REGISTER]: **6 trusted questions** (legacy, one `verified_language` each; GR-87). **No language is Judge0-certified** for any canonical question (engineering report §8: every row "Judge0 certification: NO").
3. **Nothing in this document is a result.** Every number below is either (a) quoted from the register or a prior report with its source, (b) a formula, or (c) a [WORKED EXAMPLE] on [ASSUMPTION] inputs. None of it describes SparkLM learners, items or graders.
4. **No educational claim is currently permitted** (§12 table). The only claims currently supportable are local engineering facts (e.g. "promotion refuses stand-in evidence on the local test database").
5. **This plan does not gate 18 December.** Its purpose is to make the later research defensible: decide estimands, units, clustering, thresholds and governance *before* any data exist, so that nothing is chosen after seeing the data.

---

## 1. EXPLANATION FOR THE PROJECT OWNER — BEGINNER-FRIENDLY

**Terms first.**
- *False accept (FA):* the grader says "correct" to a program that is wrong.
- *False reject (FR):* the grader says "wrong" to a program that is correct.
- *Fault family:* a group of wrong programs that fail in exactly the same way (on the same inputs). Twenty copies of the same mistake count as **one** family.
- *Cluster:* a group of observations that are alike for a shared reason (the same learner, the same class, the same fault family). Observations in one cluster carry less information than the same number of unrelated observations.
- *ICC (intra-class correlation):* a number from 0 to 1 saying how alike observations in one cluster are. 0 = unrelated; 1 = identical.
- *Design effect:* how many times larger a sample must be because of clustering.
- *Calibration:* when the model says "70% chance of success", about 70% of such cases should actually succeed.
- *Surrogate:* a quick measurement (e.g. "solved the next problem") used in place of the outcome we really care about (e.g. "can still solve this kind of problem unaided a month later"). A surrogate must be *shown* to track the real outcome before it can replace it.
- *OPE (off-policy evaluation):* estimating how a different recommendation rule *would* have done, using logs of the current rule. Only possible if the current rule sometimes makes random choices and records their probabilities (*propensities*).
- *Pre-registration:* writing down the question, the analysis and the decision rule *before* looking at the data.
- *MDE / MDES (minimum detectable effect size):* the smallest true effect a study of a given size has a good chance (usually 80%) of detecting.

**The problem before.** Earlier research rounds designed experiments, but the inputs they need — learners, trusted questions in five languages, measured grader error — do not exist yet. Without a written plan, there is a risk that thresholds, outcomes and subgroups get chosen *after* seeing early data, which makes any later claim look stronger than it is.

**What this plan does, in simple words.** It lists, for every kind of claim SparkLM might one day want to make ("the grader is reliable in Java", "the learner model is calibrated", "SparkLM helps people learn"), exactly what evidence is required, how to measure it honestly when observations are clustered, how big a study would need to be (with formulas and *clearly made-up* example inputs), and what privacy and consent rules apply.

**How things stand now.** No claim about learning or learners can be made. The grader's error rates are unmeasured on the real runtime. Five learners and six trusted questions are far too few for any study.

**A practical example.** Suppose 100 wrong Java programs are all accepted-or-rejected by the grader, but 80 of them are copies of the same mistake. Counting 100 independent tests would make us far too confident. This plan counts **fault families** instead, so the 80 copies count once.

**What the plan proves.** Nothing empirical. It fixes the *method* in advance.

**What it does not prove.** That SparkLM's grader, model or recommendations are good; that any study is feasible at SparkLM's size; that the example numbers are realistic.

**What remains.** Owner decisions (§13): error thresholds, ethics route, consent model, randomization, dataset permission, budgets.

**Why the next step is needed.** Without measured grader error on the real runtime (a Judge0 campaign), and without consenting learners, every later research step is blocked. The plan orders the steps so the cheapest, no-learner steps come first.

---

## 2. Scope, phasing and five-language rule

### 2.1 Phases (each needs its own authorization; none is authorized by this document)

| Phase | What it does | Needs learners? | Needs authorization for |
|---|---|---|---|
| **R0 — Now, local** | Pre-registration drafts; governance documents; simulation (E-A6, E-A7 extensions; misclassification-aware likelihood for GR-49); spec-grounding experiment E-Q8 on synthetic or existing question specs; fault-corpus *design* | No | Nothing beyond local work (owner may still wish to approve) |
| **R1 — Grader reliability on the real runtime** | FA/FR (E-Q1, E-Q2) per (question version × language × runtime) on Judge0; E-Q4 parity; E-Q5 authority independence | No | Judge0 spend beyond the 180-submission certification campaign; α values [POLICY] |
| **R2 — Logging only (ε = 0)** | `PolicyDecision` logging (Round 2.1 §12.3) — candidate sets, support sets, propensities (all 1 for top-1), eligibility snapshots | Yes (consented) | Logging unit; consent/privacy framework (§11) |
| **R3 — Pilot** | Variance, ICC, attrition, isomorph difficulty equivalence; learner-model calibration descriptives | Yes | Ethics approval; consent; recruitment |
| **R4 — Within-learner randomization** | E-L1 (scheduler randomization), E-L4 / MRT, ε > 0 inside safe set | Yes | GR-40 randomization; ethics |
| **R5 — Between-learner RCT** | E-L2 / E-L3 | Yes, many | Ethics; partner sites; power from R3 |

### 2.2 Five-language rule (owner rule A)

Python, JavaScript, Java, C and C++ are **separate strata** in every grader-reliability, calibration and outcome analysis. Certification, trust and FA/FR bounds are **never pooled or inherited across languages**. Cross-language analysis (E-Q4) is a *contrast* between per-language estimates, never a substitute for them.

| Research workstream | Python | JavaScript | Java | C | C++ |
|---|---|---|---|---|---|
| Judge0 certification (prerequisite) | Not done | Not done | Not done | Not done | Not done |
| Per-language mutant / fault catalogue (GR-92) | Partial (legacy mutation gate) | None | None | None | None |
| FA/FR corpus (E-Q1/E-Q2) | Not started | Not started | Not started | Not started | Not started |
| Known language-specific risks [REGISTER] | — | int64 returns unsupported (GR-142, D5) | JDK float formatting; import stripping (GR-139) | learner `main` under function binding; `long` width, signals (GR-139) | as C (GR-139) |
| Execution kinds certifiable (GR-138) | function only | function only | function only | function only | function only |
| Learner data | None (GR-01) | None | None | None | None |

---

## 3. Workstream 1 — Trusted question supply and authoring quality (GR-02, GR-48, GR-22, GR-13)

### 3.1 Why supply is a research problem, not only an engineering one

An adaptive policy needs, per knowledge component (KC) and per difficulty band, several *eligible* practice items, plus a **reserved pool of isomorphic items never used for practice** for delayed outcome tests (Round 2 §13.3 [PRIOR REPORT]). Each item must be certified **per language**. Certification at a fixed α requires a minimum number of **distinct fault families** (§5.4), which simple CS1 items may not support (GR-48 [REGISTER]).

### 3.2 Supply target (formula) and [WORKED EXAMPLE]

Required certified cells = (practice items + isomorph items) × languages, where

- practice items = K × B × r_p (K KCs, B difficulty bands, r_p items per KC-band),
- isomorph items = K × f × r_i (f parallel forms of the delayed test, r_i items per form per KC).

[WORKED EXAMPLE] with [ASSUMPTION] K = 10, B = 3, r_p = 3, f = 2, r_i = 2:
practice = 90, isomorph = 40, items = 130, cells = 130 × 5 = **650 certification cells**. With today's supply (6 legacy trusted questions, 0 Judge0-certified canonical cells) the gap is essentially the whole target.

### 3.3 Authoring-quality measurement

| Quantity | Definition | Unit / cluster | Uncertainty |
|---|---|---|---|
| Gate funnel yield | Fraction of drafted items passing each stage S0–S14 (Round 2.1 §14) and each per-language certification | Item; cluster = author or generator batch | Wilson interval on effective n (§6.3) |
| Rejection reasons | Counts by stage and reason code | Item | Descriptive |
| Authoring cost | Operator minutes per certified cell, by language | Cell; cluster = operator | Median, IQR |
| Educational-review reliability (E-Q7) | Agreement between two human raters per rubric criterion | Item | Cohen's κ with CI [STANDARD METHOD]; κ = (p_o − p_e)/(1 − p_e) |
| LLM screener validity | Agreement of LLM screener with human consensus | Item | κ; note prior r = 0.07 (GR-22 [REGISTER]) — the screener is presumed unusable until shown otherwise |
| Isomorph structural equivalence (pre-data) | Checklist: same KC set, same control structures, same input domain shape, different surface | Item pair | Two-rater agreement |
| Isomorph difficulty equivalence (post-data, R3) | Difference in success probability between parallel forms | Item pair; cluster = learner | Equivalence test (TOST [STANDARD METHOD]) against margin Δ_eq [POLICY] |
| KC tagging validity (GR-13) | Two independent taggers; later, learning-curve fit by KC | Item × KC | κ; learning-curve residuals (R3+) |

**Supply-starvation diagnostic (GR-48).** For each candidate item and language, record F_attainable (distinct families the generators can produce) against F_min(α) (§5.4). Items with F_attainable < F_min are **UNATTAINABLE** at that α; report the fraction. This gives the supply-versus-α curve the owner needs to choose α (Round 2.1 E-T1 [PRIOR REPORT]) — **but α must be pre-registered before the R1 campaign is run** (§9.3), or the choice is made on the data.

---

## 4. Workstream 2 — Independent reference and specification review (GR-31, GR-08)

### 4.1 The threat

A **common-mode error** is a mistake in the specification itself: every reference, brute-force solver, validator and checker derived from that specification is wrong in the same way, so agreement between them proves nothing (GR-31 [REGISTER]; Round 2.1 §7 [PRIOR REPORT]). The engineering report's own audit says single-reference parity per language "cannot detect a shared misconception between the answer key and the references" (§18 item 7 [PRIOR REPORT]).

### 4.2 Required process (adopts Round 2.1 §7.3 G1–G8, with independence made explicit)

| Step | Requirement | Independence condition |
|---|---|---|
| G1 Statement freeze | Digest of statement, examples, constraints | — |
| G2 Clause decomposition | Clauses R1..Rn typed and traced to statement spans or marked IMPLICIT | — |
| G3b Independent formalization | Two specifications of validator + output relation, compared by differential testing | **Blind:** the second formalizer sees **only the learner-visible statement**, never the reference, hidden suite or first spec. Different person, or different model family + prompt, recorded. |
| G3c Example consistency | Every statement example passes the validator and is reproduced by every authority in every language | — |
| G4 Resolution | `SpecDecision` per flagged clause; **statement amended** so the reading is visible (GR-45) | Decider ≠ original author where possible |
| G5 Risk tier | A / B / C (quarantine) | Tier B second reviewer is a different **person**, not merely a different account (GR-106, GR-134, GR-153 [REGISTER]) |
| G6 Spec mutation (E-Q8) | Seeded spec defects; measure detection | Seeding done by someone who does not perform detection |
| G8 Post-publication signal | Many independent learners fail one case with the same alternative output → clause review | Needs learners (R2+) |

**Independence cannot be proven; it can only be (a) recorded as a process fact and (b) tested by seeded-defect detection.** A single-developer project has a structural independence deficit; §13 asks the owner who the second human reviewer is.

### 4.3 E-Q8 measurement design (feasible in R0, locally)

- **Unit:** seeded spec mutant. **Cluster:** mutation operator (tighten/loosen bound; swap tie-break; drop empty-input clause; inclusive↔exclusive; change overflow width; change ordering requirement) × question.
- **Estimands:** detection sensitivity per operator, S_o = P(flagged | mutant of operator o); false-alarm rate on unmutated specs, FAR = P(flagged | no mutation).
- **Interval:** per operator, exact Clopper–Pearson [STANDARD METHOD]; across operators, report the **range and the worst operator**, not a pooled rate. With few operators (< ~10 [ASSUMPTION]) a cluster bootstrap is not reliable (Round 2.1 §5.5 [PRIOR REPORT]).
- **Wilson interval** (for reporting per-operator rates with moderate n) [STANDARD METHOD]:
  (p̂ + z²/(2n) ± z·√(p̂(1−p̂)/n + z²/(4n²))) / (1 + z²/n).
- **What it can conclude:** the grounding process's sensitivity to the *seeded* defect classes. **What it cannot conclude:** the real prevalence of spec errors, or detection of unseeded classes.
- **Per language:** spec mutants are language-neutral, but their effect on each language's binding/harness is checked per language (a C/C++ width clause may matter where Python's does not).

### 4.4 Reference-independence experiment (E-Q5, H3) — R0/R1

Seed faults into one authority (reference, brute-force solver, property checker, validator) and measure the rate at which the *other* authorities disagree. Unit = (question, seeded-fault family); analysis = mixed-effects logistic regression with a question random effect (§6.4). Conclusion: which authority classes add independent detection. Does **not** address common-mode spec errors (that is E-Q8).

---

## 5. Workstream 3 — False-accept / false-reject measurement (GR-03, GR-09, GR-32, GR-33, GR-92)

### 5.1 Adopted protocol

Adopt Round 2.1 §5.6 [PRIOR REPORT] unchanged as the certification protocol:

- **Sampling unit:** fault family (FA); correct-variant family (FR).
- **Certification level:** (question version q, v) × language L × runtime R. **Never pooled across languages or runtimes.**
- **Certification bound:** exact one-sided Clopper–Pearson on **one randomly chosen representative program per family** (seed recorded). Under exchangeable families this is valid by construction; Round 2.1's simulation [SIM, synthetic only] gave coverage 0.97–1.00 for this design.
- **Never:** pooled-program CP, Wald, or naive bootstrap (pooled CP fell to 0.76–0.82 coverage at ρ ≈ 0.33 in that simulation [PRIOR REPORT §5.5]).

### 5.2 Estimands

- Family-average FA: FA_fam = (1/F) Σ_f a_f, where a_f = accepted programs in f / programs in f (primary).
- Program-average FA (secondary; differs when family size is informative).
- FR_fam analogously over correct-variant families.
- Per (q, v, L, R) only; language-level and bank-level summaries are *distributions* of per-cell bounds (count above α, worst items), never averages that hide an item.

### 5.3 Clopper–Pearson one-sided upper bound [STANDARD METHOD]

With x accepted representatives out of F families, the one-sided upper bound at confidence c is

  p_U = Beta⁻¹(c; x + 1, F − x)  (and p_U = 1 if x = F).

For x = 0 this reduces to p_U = 1 − (1 − c)^(1/F).

### 5.4 Minimum families F_min [WORKED EXAMPLE]

Zero accepted families: F_min = ⌈ ln(1 − c) / ln(1 − α_FA) ⌉.

| c [POLICY, example] | α_FA [POLICY, example] | F_min (x = 0 allowed) | F needed if x = 1 is allowed |
|---|---|---|---|
| 0.95 | 0.10 | 29 | — |
| 0.95 | 0.05 | 59 | 93 |
| 0.95 | 0.02 | 149 | — |

(Check: 0.95^59 = 0.0485 ≤ 0.05 and 0.95^58 = 0.0511 > 0.05. For x = 1: P(X ≤ 1 | 93, 0.05) = 0.0500 and P(X ≤ 1 | 92, 0.05) = 0.0521.) These are consequences of the formula, not SparkLM measurements.

**Cost arithmetic [WORKED EXAMPLE].** [ASSUMPTION] 12 hidden cases per question, every case submitted separately, no early stop; unit price ≈ $0.0017 per submission (the observed figure quoted in engineering report §6 [PRIOR REPORT]).
- One cell at α = 0.05, c = 0.95: 59 × 12 = 708 submissions (upper bound).
- The 6 trusted questions × 5 languages = 30 cells: 21,240 submissions ≈ $36 (FA only; FR adds its own families).
- The §3.2 target of 650 cells: 460,200 submissions ≈ $782, plus the cost of *generating* 59 distinct families per cell, which may be impossible for simple items (GR-48).

### 5.5 Label reliability (GR-32) and worst-case bounds

Labels: **known-faulty**, **known-correct**, **uncertain** (Round 2.1 §5.4 [PRIOR REPORT]).

Partial-identification (Manski-style) bounds [STANDARD METHOD]. Let A = known-faulty accepted, N = known-faulty total, U_a = uncertain and accepted, U_r = uncertain and rejected (all at family level):

- FA_lower = A / (N + U_r)  (every uncertain-rejected is faulty; every uncertain-accepted is correct)
- FA_upper = (A + U_a) / (N + U_a)  (every uncertain-accepted is faulty; every uncertain-rejected is correct)

Report the primary estimate (uncertain excluded), both bounds and the counts.

**Label audit sample size.** To show label error ≤ e with zero observed audit errors at confidence c, audit n_audit = ⌈ln(1 − c)/ln(1 − e)⌉ randomly chosen labels — e.g. [WORKED EXAMPLE] e = 0.05, c = 0.95 → 59. Audit by a human who did not produce the labels.

### 5.6 The fault-exposure limit (GR-33) — made explicit

**Problem.** A program can only be *labelled* faulty if some authority-generated input exposes a difference from the authority. Let Φ be the population of truly faulty programs, E ⊂ Φ those exposed by the authority input pool, and assume [ASSUMPTION] the hidden suite is drawn from that pool. Then a fault not in E is also unexposed by the suite and is accepted with probability 1. So

  FA_true = P(E) · FA_E + (1 − P(E)) · 1,

and the measured FA_E is a **lower bound** on FA_true whenever P(E) < 1. P(E) is **not identifiable** from the corpus alone.

**Mitigations (each with its own assumption):**

1. **Exhaustive small-domain testing.** Where the input domain (after constraints) is enumerable, test every input: P(E) = 1 for input-determined faults. Report which cells qualify.
2. **Independent second exposure channel + capture–recapture** [STANDARD METHOD]. Channel A = the authority-generated pool; channel B = an independently produced input set (human adversarial inputs from the clause list; property-based fuzzing with a different generator and long budget). With n₁ families exposed by A, n₂ by B, m by both, the Chapman estimator of exposable families is

   N̂ = (n₁ + 1)(n₂ + 1)/(m + 1) − 1, and unseen ≈ N̂ − (n₁ + n₂ − m).

   [WORKED EXAMPLE] [ASSUMPTION] n₁ = 40, n₂ = 30, m = 24 → N̂ = 41·31/25 − 1 ≈ 49.8; observed distinct = 46; ≈ 4 unseen. **Assumption:** the channels expose faults independently. Both channels derive from the same specification, so a common-mode misreading violates this (and makes N̂ too low). Heterogeneous "catchability" also biases N̂ low. Report N̂ as a *sensitivity indicator*, never as a correction to FA.
3. **Real wrong submissions (R2+).** Programs later found faulty by learner-disagreement (G8) or manual review, but accepted at the time, give a direct empirical check of the unexposed mass for that item.
4. **Reporting rule.** Every FA statement reads "FA on faults exposable by <channels> ≤ bound", never "FA ≤ bound".

### 5.7 Surrogate faults vs real faults (GR-09, E-Q3)

Mutants and LLM-generated faults are surrogates for real learner faults. Prior evidence: max-mutation-score suites missed 29–55% of faulty implementations (GR-09, R10 [REGISTER]). E-Q3 (Round 2.1 §17.1 [PRIOR REPORT]) — rank correlation and calibration slope of surrogate FA against real-fault FA across questions — needs real wrong submissions (R2+). Until then, certification states which corpus it is relative to. LLM-generated faults: mode collapse is a known risk (Round 2 [PRIOR REPORT]); **Gemini must not be used for fault generation until GR-143 (exposed key) is closed** [REGISTER]: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation.

### 5.8 Per-language catalogues (GR-92)

No non-Python mutant catalogue exists [REGISTER]. R1 requires, per language, a mutation-operator catalogue reviewed for that language's semantics (integer width, overflow, signed/unsigned, string immutability, off-by-one in loops, `==` vs `.equals`, float formatting), with equivalent-mutant handling. Families are formed per language.

### 5.9 FR specifics

Correct-variant families = algorithmic strategy × idiom × output-representation class. Often few exist, so FR bounds will be wide; report honestly. Separate checker-attributable FR (C-FR) and specification-ambiguity FR (GR-45) from suite-attributable FR (Round 2.1 §6.2 [PRIOR REPORT]).

---

## 6. Workstream 4 — Cluster-aware uncertainty (GR-29, GR-26)

### 6.1 Clustering structure by claim class

| Claim class | Observation | Clusters (crossed or nested) |
|---|---|---|
| Grader FA/FR | Program verdict | Fault family ⊂ lineage (same reference / model+prompt / author) |
| Spec grounding | Seeded spec mutant | Mutation operator × question |
| Learner-model prediction | Attempt | Learner **crossed with** item; learners nested in cohort/class/site |
| Policy (OPE / MRT) | Decision | Decision ⊂ learner (⊂ cohort) |
| Learning outcome | Delayed test item response | Item crossed with learner; learner ⊂ class ⊂ site |

### 6.2 Design effect and effective sample size [STANDARD METHOD]

Equal cluster sizes m, ICC ρ:  **DEFF = 1 + (m − 1)ρ**, **n_eff = n / DEFF**.

Unequal sizes (mean m̄, coefficient of variation CV):  DEFF ≈ 1 + ((CV² + 1)m̄ − 1)ρ.

[WORKED EXAMPLE] [ASSUMPTION] 30 learners × 20 eligible attempts = 600 attempts, ρ = 0.20: DEFF = 1 + 19 × 0.20 = 4.8; n_eff = 600/4.8 = **125**. A naive analysis would treat 600 attempts as 600 independent units.

### 6.3 Proportions with clustering

- Report a Wilson interval (§4.3) computed with **n_eff** in place of n (and p̂ unchanged) as a quick screen. Round 2.1's simulation showed the design-effect correction is adequate only with many clusters and non-rare events [PRIOR REPORT §5.5]; for rare events with few clusters use the representative-per-cluster exact bound (§5.1).

### 6.4 Mixed-effects (GLMM) models [STANDARD METHOD]

For binary outcomes with learner i, item j:

  logit P(y_ij = 1) = β₀ + xᵢⱼᵀβ + u_i + v_j,  u_i ~ N(0, σ_u²), v_j ~ N(0, σ_v²) (crossed random effects).

Latent-scale ICC for learners: ρ_learner = σ_u² / (σ_u² + σ_v² + π²/3).

Use for: E-Q4 language contrasts (language fixed effect, question random effect), E-Q5, E-L outcome analyses. Report conditional (subject-specific) effects and, where a population claim is made, marginalized effects.

### 6.5 GEE with robust (sandwich) variance [STANDARD METHOD]

Estimating equation over clusters i: Σᵢ Dᵢᵀ Vᵢ⁻¹ (yᵢ − μᵢ(β)) = 0, working correlation (e.g. exchangeable). Robust variance:

  Var(β̂) = B⁻¹ M B⁻¹, B = Σᵢ Dᵢᵀ Vᵢ⁻¹ Dᵢ, M = Σᵢ Dᵢᵀ Vᵢ⁻¹ rᵢ rᵢᵀ Vᵢ⁻¹ Dᵢ.

With few clusters, the plain sandwich under-covers: use a small-sample correction (e.g. Mancl–DeRouen or CR2/Bell–McCaffrey [STANDARD METHOD]) and t-reference with (J − p) degrees of freedom. The threshold for "few" is to be pre-registered [ASSUMPTION: treat J < 40 as few]. For **crossed** clustering (learner × item) GEE with one-way clusters is insufficient; use the GLMM or two-way cluster-robust variance [STANDARD METHOD].

### 6.6 Cluster bootstrap [STANDARD METHOD]

Algorithm: resample **clusters** with replacement (J draws), keep each drawn cluster's observations together, recompute the statistic; repeat B times [ASSUMPTION: B ≥ 2,000]; percentile or BCa interval. **Restrictions (from Round 2.1 §5.5 [SIM, synthetic]):** fails at low FA and few families (coverage as low as 0.10–0.66), because all-zero resamples give a zero bound. Use only for analysis (never certification), only with J ≥ J_boot [POLICY] and non-rare events. For learner-level outcome analyses, resample learners (or classes, if randomized by class).

### 6.7 Beta-binomial profile bound [STANDARD METHOD]

For FA using all programs: a_f ~ Beta(μ, κ); within-family ρ = 1/(κ + 1); profile-likelihood upper bound on μ. Round 2.1 simulation coverage 0.92–1.00 [PRIOR REPORT] — near nominal, **not guaranteed**: secondary only, never certifying until validated on pilot data.

### 6.8 Estimating the ICC itself [STANDARD METHOD]

Large-sample variance of the ANOVA ICC estimator with J clusters of size m:

  Var(ρ̂) ≈ 2(1 − ρ)² [1 + (m − 1)ρ]² / [m(m − 1)(J − 1)].

[WORKED EXAMPLE] [ASSUMPTION] ρ = 0.20, m = 20, J = 30: Var ≈ 2 × 0.64 × 23.04 / 11,020 = 0.00268; SE ≈ 0.052; approximate 95% CI ≈ 0.20 ± 0.10. A 30-learner pilot would pin ρ only roughly — enough for planning, not for confirmatory use. Plan with a conservative value (upper CI limit), not the point estimate.

### 6.9 Multiplicity (GR-26)

Holm across language contrasts and across the model ladder (M0–M5) [PRIOR REPORT]; one pre-registered primary outcome per confirmatory study; everything else labelled exploratory.

---

## 7. Workstream 5 — Calibration by language, question type and subgroup (GR-15, GR-49)

### 7.1 Two different calibrations

1. **Prediction calibration** — the learner model's p̂ against observed eligible outcomes.
2. **Trust calibration** — whether certified bounds hold: over certified cells, the fraction whose later-observed FA (from real submissions, §5.6 item 3) exceeds the certified UCB should be ≤ about (1 − c) **among truly bad items** (Round 2.1 §5.3 [PRIOR REPORT]). This is checkable only after R2.

### 7.2 Metrics [STANDARD METHOD]

- Calibration-in-the-large and slope by logistic recalibration: logit P(y = 1) = a + b · logit(p̂); ideal a = 0, b = 1.
- ECE with equal-mass bins: ECE = Σ_b (n_b/N) |ȳ_b − p̄_b|; reliability diagram.
- Brier score and its decomposition; log-loss (primary for model comparison).
- Decision error at the mastery threshold τ_m [POLICY]: false mastery, false non-mastery.
- Interval coverage of the learner-model's uncertainty (GR-49: Stage-0 update under-covered at 0.77–0.87 in simulation under noisy labels or misspecified difficulty [REGISTER]).

### 7.3 Strata

| Stratum | Levels | Notes |
|---|---|---|
| Language | Python, JavaScript, Java, C, C++ | Never pooled for certification; for prediction, fit a language interaction and report per language |
| Question type / execution kind | function, in_place, operations, io_stream | Only `function` is certifiable today (GR-138) — the others report "not certifiable" |
| Difficulty rung, KC | as authored | KC validity unproven (GR-13) |
| Learner subgroup | Prior-experience tertile (pre-test), new vs returning, self-reported first programming language [ASSUMPTION: these are the minimal non-sensitive subgroups] | Demographic subgroups (gender, age band, disability, region) only with explicit consent and ethics approval (§11) [OWNER] |

**Method.** Estimate stratum-specific calibration inside one hierarchical model (stratum × logit(p̂) interaction with partial pooling) rather than separate per-stratum fits, to avoid noise-driven "miscalibration". CIs by learner-level cluster bootstrap. Below a pre-registered minimum n per stratum [POLICY] report "insufficient data" — never omit the stratum.

**Sample size per calibration bin [WORKED EXAMPLE].** Half-width w for a bin proportion near p: n ≈ z² p(1 − p)/w² × DEFF. [ASSUMPTION] p = 0.5, w = 0.05, DEFF = 4.8 → 385 × 4.8 ≈ **1,844 eligible attempts per bin per stratum**. Ten bins × five languages multiplies this; the plan therefore pre-registers **coarse** strata (e.g. 5 bins, language only) for the first analysis.

**Known tension [STANDARD METHOD].** Calibration within groups and equal error rates across groups cannot generally both hold when base rates differ (results attributed to Kleinberg et al. and Chouldechova; citation to be verified). The plan reports both and states which is prioritized [OWNER].

### 7.4 Misclassification-aware likelihood (GR-49) — R0 simulation, R1 inputs

P(y_obs = 1) = P(correct)·(1 − fr_i) + (1 − P(correct))·fa_i, with fa_i, fr_i from the item's certification evidence (Round 2.1 §8.3 [PRIOR REPORT]). R0: test coverage in simulation across the E-A6 scenarios. Using it in production requires R1's per-item, per-language fa_i/fr_i — and their uncertainty, which this formula ignores (a gap; §14).

---

## 8. Workstream 6 — Delayed learner outcomes and surrogate validation (GR-12, GR-05, GR-14)

### 8.1 Primary distal outcome

**Delayed, unaided performance on isomorphic items** of the same KC, from the reserved pool, never practised, certified per language, scored by certified suites, with a sampled human check (Round 2 §13.3 [PRIOR REPORT]). Delay ≥ 7 days [POLICY]; Lindsey used 28 days [PRIOR REPORT]. Transfer items (new combinations of KCs) are secondary.

Measurement caveats: (a) isomorph difficulty must be equated (§3.3); (b) the post-test language must match the practice language, or a cross-language transfer question is being asked instead; (c) unaided = no agent, no hints, no Run-scratchpad hints [ASSUMPTION about what "unaided" excludes — to be pre-registered].

### 8.2 Candidate surrogates

| Surrogate | Why plausible | Main risk |
|---|---|---|
| Next-attempt eligible success | Dense, immediate | Reflects short-term performance, not retention |
| Model-estimated mastery gain (Δθ or Δp̂) | Used in literature as dense reward (Round 2 [PRIOR REPORT]) | Model misspecification; grader error feeds it (GR-49) |
| Time-to-accept / attempts-to-accept | Cheap | Confounded by item difficulty and engagement |
| Spaced-retrieval success at short delay (1–2 days) | Closer to retention | Still not unaided delayed |

### 8.3 Validation design

1. **Individual-level association (R3).** Within learners, regress the distal outcome on the surrogate (GLMM, §6.4); report correlation and calibration of surrogate → distal per language. **Necessary, not sufficient.**
2. **Treatment-level surrogacy (R4/R5).** In each randomized contrast (E-L1, E-L4, E-L2), estimate the effect on the surrogate (α_s) and on the distal outcome (β_d). A surrogate is useful for decisions only if α_s predicts β_d across contrasts. Classical criteria (Prentice) and the meta-analytic approach need **several** randomized comparisons [STANDARD METHOD]; with one trial, report the ratio β_d/α_s with CI and state that surrogacy is unvalidated.
3. **Surrogate paradox check.** Pre-register the direction: a policy that raises the surrogate but lowers the distal outcome in any contrast disqualifies the surrogate.
4. **Until validated,** immediate correctness and engagement are **guardrail metrics only, never rewards** (Round 2 §8.E [PRIOR REPORT]).

### 8.4 Forgetting (GR-14, GR-41)

Existing forgetting evidence is declarative memory only [REGISTER]. Programming-specific forgetting is measured only through E-L1 with randomized review timing; scheduler state is logged at each decision (GR-41) so that scheduling and forgetting are not confounded.

---

## 9. Workstream 7 — Baseline comparisons

| Claim class | Baselines (all pre-registered; none may be added after outcomes are seen) |
|---|---|
| Grader reliability | (a) `dcore-policy-0` fixed gate — ≥ 12 cases + mutation gate + two references (GR-03); (b) case count only; (c) mutation score only; (d) single reference without independent formalization |
| Spec grounding | (a) no grounding (author's spec only); (b) checklist only; (c) checklist + independent formalization |
| Learner-model prediction | Base rate; item-mean; M0 legacy Elo; M1 ADF (Stage 0); M2 PFA/Best-LR; M3 LKT + recency (Round 2.1 §17.3 [PRIOR REPORT]); deep models offline only |
| Policy | Current deterministic Stage-0 rule; uniform random within the safe set U_t; static representative sequence (van Klaveren-style [PRIOR REPORT]) |
| Learning outcome | Static practice of the **same items**, time-matched; business-as-usual course practice; for the agent: no agent vs hint-only vs unrestricted (E-L3) |

Rules: baselines get the same items, the same languages, the same eligibility gate and the same time budget; any difference other than the manipulated factor is a confound and is recorded.

---

## 10. Workstream 8 — Pre-registration template

To be filed (venue [OWNER], e.g. a time-stamped public registry or a dated, hashed commit) **before** any outcome data for the study are accessed.

```text
PRE-REGISTRATION — SparkLM study <ID>, version <n>, date <YYYY-MM-DD>
0  Data status at registration: "No outcome data for this study accessed." (state exactly what HAS been seen, e.g. pilot variances)
1  Claim class (1 technical / 2 trust calibration / 3 prediction / 4 policy / 5 learning outcome) and the §12 row it targets
2  Hypotheses: confirmatory (numbered, directional) vs exploratory (listed, labelled)
3  Estimand: population; variable; treatment/condition; handling of intercurrent events
     (technical/provider failures, ineligible attempts per KNOWLEDGE_EVIDENCE, items quarantined mid-study, grader defects found later);
     summary measure (difference, ratio, rate)
4  Units and clusters: observation unit; randomization unit; cluster levels (crossed/nested)
5  Languages and runtimes: per-language strata; runtime identities (Judge0 language ids + versions); item certification versions (digests)
6  Item pools: practice pool; reserved isomorph pool; certification status per (item, language); α_FA, α_FR, c in force
7  Design: arms; randomization probabilities; allocation concealment; seed custody; blinding
8  Outcomes: primary (one); secondary; timing; scoring method; surrogates (labelled as such)
9  Baselines/comparators (§9)
10 Sample size: formula; every input with source (pilot value + CI, or [ASSUMPTION]); MDES; attrition allowance
11 Analysis: model; uncertainty method (§6); small-sample corrections; software and version
12 Multiplicity: correction method and family of tests
13 Missing data: mechanism assumptions; primary method; sensitivity analysis
14 Subgroups: pre-specified, with interaction tests; all others exploratory
15 Sensitivity analyses: label uncertainty bounds (§5.5); grader-error scenarios (E-A6); per-language exclusion
16 Stopping rules: harm guardrails; futility (if any); anytime-valid methods if peeking
17 Exclusions: pre-specified only
18 Data quality gates: items whose certification is withdrawn mid-study -> deterministic replay + pre-specified handling
19 Governance: ethics approval id; consent form version; data protection basis; retention
20 Decision rule: which result permits which claim (§12); what result would count against the hypothesis
21 Deviations log: every deviation dated, justified, reported
22 Availability: analysis code; de-identified data (if consent allows)
```

---

## 11. Workstream 9 — Randomization and OPE requirements (GR-40, GR-18)

### 11.1 Current state

ε = 0 (deterministic); randomization is **not authorized** (GR-40, open by design [REGISTER]). Under a deterministic logger, any policy that would choose an item the logger never chose in that context has **no support**; doubly-robust estimators do not fix this (Round 2.1 §12.1 [PRIOR REPORT]).

### 11.2 Logging requirements (implementable at ε = 0, phase R2)

Adopt the `PolicyDecision` record of Round 2.1 §12.3 [PRIOR REPORT]: policy/model/calibration/trust/scheduler versions; context snapshot; candidate set with eligibility, readiness, due flags, p̂ and its variance, current and alternative scores and exclusion reasons; support set U_t; **propensities for every item in U_t, logged at decision time, never re-estimated**; ε and RNG draw; chosen item and reason; outcome links (next attempt, delayed isomorph events). Add: **language** and **runtime identity** of the chosen item, and the item's certification version, so OPE can be stratified per language.

### 11.3 Randomization rule (only when authorized)

Restricted support set U_t = top-k₁ of the current rule ∪ top choices of each pre-registered alternative, within the safe set (eligible, prerequisite-ready, inside the difficulty guard band, not in cooldown, not in the reserved isomorph pool).

  π(top-1) = 1 − ε + ε/|U_t|; π(u) = ε/|U_t| for other u ∈ U_t; with |U_t| ≤ k_max and ε/|U_t| ≥ π_floor. [ε, k_max, π_floor: POLICY]

### 11.4 Estimators and diagnostics [STANDARD METHOD]

With logged propensity π₀(aᵢ|xᵢ), target policy π_e, importance weight wᵢ = π_e(aᵢ|xᵢ)/π₀(aᵢ|xᵢ), reward rᵢ:

- IPS: V̂_IPS = (1/n) Σ wᵢ rᵢ
- SNIPS: V̂_SNIPS = Σ wᵢ rᵢ / Σ wᵢ
- DR: V̂_DR = (1/n) Σ [ Σ_a π_e(a|xᵢ) q̂(xᵢ, a) + wᵢ (rᵢ − q̂(xᵢ, aᵢ)) ]
- ESS = (Σ wᵢ)² / Σ wᵢ²; maximum weight ≤ 1/π_floor for supported actions
- **Unsupported fraction:** share of decisions where π_e's choice ∉ U_t. If > 0, the estimate is for a *restricted* target policy; say so, or report bounds only.

**Clustering in OPE.** Decisions within a learner are dependent; compute intervals by learner-level cluster bootstrap or cluster-robust variance, and for sequential looks use anytime-valid confidence sequences (Round 2.1 E-P2 [PRIOR REPORT]).

**Reward.** For policy *evaluation*, the delayed isomorph outcome (§8.1); a surrogate only after §8.3 validation.

### 11.5 Prefer on-policy randomized designs at small n

Micro-randomized trials (E-L4) and within-learner randomization (E-L1) are more credible than OPE at SparkLM's scale (Round 2.1 §12.1 [PRIOR REPORT]). OPE is a later, secondary tool.

### 11.6 Ethics constraints on randomization

Randomize only within the safe set (no learner is given an ineligible, untrusted or out-of-band item); practice-only manipulation, never graded coursework; disclosure in the consent form that some choices are randomized.

---

## 12. Workstream 10 — Sample size, ICC, variance and MDE

**Rule:** no N is stated as a requirement until a pilot (R3) supplies variance, ICC and attrition. Every figure below is a **[WORKED EXAMPLE] on [ASSUMPTION] inputs**. z₀.₉₇₅ = 1.960, z₀.₈₀ = 0.842, (z₀.₉₇₅ + z₀.₈₀)² = 7.849.

### 12.1 Individually randomized two-arm RCT (E-L2), continuous standardized outcome [STANDARD METHOD]

n per arm = 2 (z₁₋α/₂ + z₁₋β)² (1 − R²) / δ²

| Input | Value |
|---|---|
| δ (standardized effect) | 0.30 [ASSUMPTION] |
| α (two-sided), power | 0.05, 0.80 [POLICY, conventional] |
| R² from pre-test covariate | 0 or 0.50 [ASSUMPTION] |
| Attrition | 20% [ASSUMPTION] |

Result of the arithmetic: R² = 0 → 2 × 7.849 / 0.09 = 174.4 → **175 per arm**; R² = 0.5 → 87.2 → **88 per arm**, ÷ 0.8 for attrition → **110 per arm**.

**MDES form**: MDES = M · √((1 − R²) / (P(1 − P) n)), M ≈ z₁₋α/₂ + z₁₋β (use t-quantiles for small n), P = share treated.
[WORKED EXAMPLE] n = 40 total, P = 0.5, R² = 0.5: MDES = 2.802 × √(0.5/10) = **0.63 SD** (≈ 0.64 with t-quantiles, df ≈ 37). With 5 learners no learning experiment is feasible [PRIOR REPORT].

### 12.2 Cluster-randomized RCT (randomize classes/cohorts) [STANDARD METHOD]

MDES = M · √( ρ(1 − R²₂) / (P(1 − P) J) + (1 − ρ)(1 − R²₁) / (P(1 − P) J n) ), M = t_{α/2, J−2} + t_{1−β, J−2}.

[WORKED EXAMPLE] [ASSUMPTION] J = 20 classes, n = 25 learners per class, ρ = 0.15, P = 0.5. M = 2.101 + 0.862 = 2.963 (df = 18).
- R²₁ = R²₂ = 0: √(0.15/5 + 0.85/125) = √0.0368 = 0.192 → **MDES ≈ 0.57 SD**.
- R²₁ = R²₂ = 0.5: √(0.015 + 0.0034) = 0.136 → **MDES ≈ 0.40 SD**.
Equivalent design effect: DEFF = 1 + (25 − 1) × 0.15 = 4.6.

### 12.3 Within-learner randomized design (E-L1) [STANDARD METHOD]

Items/KCs randomized to scheduler A or B within each learner; d_i = learner i's difference in delayed proportion correct.

n_learners = (z₁₋α/₂ + z₁₋β)² σ_d² / Δ², with σ_d² ≈ τ² + p(1 − p)(1/k_A + 1/k_B)

(τ² = between-learner variance of the true effect; k = delayed-test items per condition per learner.)

[WORKED EXAMPLE] [ASSUMPTION] Δ = 0.10, p = 0.6, k_A = k_B = 10, τ² = 0.01: σ_d² = 0.01 + 0.24 × 0.2 = 0.058; n = 7.849 × 0.058 / 0.01 = 45.5 → **≈ 46 learners** (≈ 48 with t-quantiles). Shows why within-learner designs are efficient at small N — but they still need tens of consenting learners and k certified isomorphs per condition per language.

### 12.4 Micro-randomized trial (E-L4) — approximation only

The authoritative method is the MRT sample-size procedure of Liao et al. (2016) [STANDARD METHOD; to be verified]. A **lower-bound approximation** for a constant standardized proximal effect d, T available decision points per learner and randomization probability p:

N ≳ (z₁₋α/₂ + z₁₋β)² / (T · p(1 − p) · d²).

[WORKED EXAMPLE] [ASSUMPTION] d = 0.10, T = 40, p = 0.5: N ≳ 7.849 / (40 × 0.25 × 0.01) = **≈ 79 learners**; if only half the decision points are available (|U_t| ≥ 2), T_eff = 20 → ≈ 157. The real calculation (small-sample correction, time-varying effects, availability) will be larger.

### 12.5 Grader-reliability sizes

See §5.4 (F_min = 29 / 59 / 149 families per cell at α = 0.10 / 0.05 / 0.02, c = 0.95) and §5.5 (label audit). These are per (q, v, L, R) cell — **multiplied by five languages**.

### 12.6 Pilot variance and ICC use

- Plan with a **conservative** pilot value: the upper confidence limit of the pilot SD (e.g. an 80% UCL, a practice attributed to Browne 1995 [STANDARD METHOD; to be verified]) and the upper CI limit of the pilot ICC (§6.8).
- The smallest effect of interest (δ, Δ) is an **educational** judgement [OWNER], fixed before the pilot; it is not derived from pilot effect estimates (pilot effects are too noisy and using them inflates false positives).

### 12.7 Feasibility verdict on assumed inputs

Even under the favourable assumptions above, the smallest credible learning study (§12.3) needs ≈ 46–48 consenting learners and a certified isomorph pool per language; an RCT needs hundreds. SparkLM has 5 learners. **A learning-outcome claim is not reachable without external partners (classes or institutions)**, which introduces site clustering (§12.2) and a governance burden (§13).

---

## 13. Workstream 11 — Data governance, consent and privacy

### 13.1 Starting facts [REGISTER]

- The 5 existing learners have **not** consented to research use [ASSUMPTION: no research consent was collected; owner to confirm]. Their data must not be used for research without retrospective consent or an ethics-approved waiver.
- Known data flows that must be resolved or excluded before research data collection: coach webhook sent hidden expected outputs + username to n8n (GR-16, partially resolved, production affected until deploy); coach receives learner code, n8n retention unknown (GR-59); Sentry may capture URLs with tokens (GR-76); agent logs unsanitized details (GR-84); a Gemini key exposed in public git history (GR-143: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation; the history is kept as an audit record).
- Production read access is a read-only role; any research extract is a separate authorization [memory: production DB state].

### 13.2 Requirements

| Area | Requirement |
|---|---|
| Ethics | Approval from an institutional ethics board (IRB or equivalent) before R3; if no institution, the owner must identify one (e.g. via a partner institution) [OWNER] |
| Legal basis / jurisdiction | Identify applicable law by learner location [ASSUMPTION: candidates include India's DPDP Act 2023, EU/UK GDPR for EU/UK learners, FERPA for US institutional records, COPPA for under-13s — to be confirmed by the owner, not legal advice] |
| Minors | Exclude under-18s, or obtain parental consent and assent [OWNER] |
| Consent | Separate, granular, withdrawable: (a) platform use; (b) research use of logs; (c) randomization; (d) delayed tests; (e) demographic questions (optional); (f) LLM processing by third parties (Gemini, n8n) |
| No disadvantage | Manipulations are practice-only; no effect on graded coursework; withdrawal without penalty |
| Minimization | Collect only fields in the pre-registration; no free-text personal data in research extracts; learner code retained only as needed for FA/FR real-fault corpora, with consent |
| Pseudonymization | Research ID = keyed hash (HMAC) of the user id, key held outside the research dataset; no usernames, emails or IPs in extracts |
| Small-cell suppression | Do not publish any stratum count below k_min [POLICY, e.g. 5–10] — at SparkLM's size, re-identification risk is high |
| Access | Named researchers only; access log; extracts stored encrypted; no copies in chat tools or LLM prompts |
| Retention | Fixed retention period [OWNER]; deletion on withdrawal where technically possible (append-only evidence tables complicate this: pseudonymize rather than delete, and say so in consent) |
| Third-party processing | No research data to n8n, Gemini or Sentry until GR-16/59/76 are resolved and disclosed and GR-143 is closed (rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation) |
| Data sharing | Public release only of aggregated or properly de-identified data, if consent allows |
| Public datasets (GR-20, GR-44) | CodeWorkout / FalconCode use requires owner permission and compliance with each dataset's licence/terms |

---

## 14. Workstream 12 — When each type of educational claim is permitted

"Permitted" = may be stated in a report or paper without misleading. Current status as of 2026-12-12.

| # | Claim | Required evidence | Current status |
|---|---|---|---|
| C0 | Engineering fact (e.g. "promotion refuses stand-in evidence"; "chain refuses incomplete campaigns") | Tests on the stated environment, labelled local/production | **PERMITTED, scoped**: local test databases only; not deployed [PRIOR REPORT §10, §15] |
| C1 | "The grader for question q, version v, is reliable in language L on runtime R" | Judge0 certification for (q, v, L, R); FA_fam and FR_fam one-sided UCB ≤ α (pre-registered) from ≥ F_min distinct families; spec grounding (§4); label audit; exposure statement (§5.6) | **NOT PERMITTED** — no Judge0 certification; no FA/FR corpus; α not set |
| C2 | "Grader reliability differs (or not) between languages" (H2) | C1 evidence in all five languages for the same questions; E-Q4 hierarchical model; Holm | **NOT PERMITTED** |
| C3 | "Diverse authorities detect more reference defects than a same-family second reference" (H3) | E-Q5 seeded-fault experiment | **NOT PERMITTED** — not run (feasible locally, R0/R1) |
| C4 | "Spec grounding detects specification errors" | E-Q8: detection per seeded operator with exact CIs; false-alarm rate. Scope: seeded classes only | **NOT PERMITTED** — not run (feasible in R0) |
| C5 | "Assessment error of size X would bias learner estimates by Y" | E-A6 simulation, reported as conditional on stated scenarios | **PERMITTED ONLY AS** "under simulated scenario S" sensitivity statements; never as SparkLM's real effect |
| C6 | "The trust gate reduces learner-model bias on SparkLM" | Measured per-item, per-language fa_i/fr_i (C1) + eligible SparkLM data + replay | **NOT PERMITTED** (GR-01, GR-03) |
| C7 | "Learner model M predicts performance better than baseline B" | Held-out learner-level / forward-time CV log-loss, calibration, paired learner bootstrap; Holm across ladder; on SparkLM eligible data or permitted public datasets | **NOT PERMITTED** — 0 eligible interactions; dataset permission absent (GR-44) |
| C8 | "The model is calibrated by language / question type / subgroup" | §7 per stratum with cluster-aware CIs and minimum n | **NOT PERMITTED** (GR-15) |
| C9 | "Mastery estimates are valid" | KC validity (GR-13) + calibration + agreement with delayed isomorph outcome | **NOT PERMITTED** |
| C10 | "Surrogate S can stand in for delayed learning" | §8.3: individual association + treatment-level surrogacy across ≥ several randomized contrasts | **NOT PERMITTED** (GR-12) |
| C11 | "Policy A beats policy B on the logged reward" | ε > 0 inside U_t; logged propensities; ESS, unsupported fraction, CI on difference below margin; learner-clustered | **NOT PERMITTED** (GR-40: randomization not authorized; no logs) |
| C12 | "Micro-decision X (review vs new, target band) has a proximal causal effect" | MRT (E-L4), pre-registered, powered | **NOT PERMITTED** |
| C13 | "Scheduling improves retention of programming KCs" | E-L1 within-learner randomization, delayed unaided isomorph tests ≥ delay [POLICY] | **NOT PERMITTED** (GR-14) |
| C14 | "SparkLM's adaptivity improves learning vs static practice" | Pre-registered RCT (E-L2), delayed unaided isomorph post-test, powered from pilot ICC/variance, ethics, certified items in force for every language used | **NOT PERMITTED** (GR-05; the supplied RCT R13 is null or negative for adaptivity [REGISTER]) |
| C15 | "The AI tutor/agent improves learning" | E-L3 three-arm RCT with leakage audits | **NOT PERMITTED** |
| C16 | "Effect holds for subgroup G" | Pre-registered subgroup with powered interaction test | **NOT PERMITTED** |
| C17 | "Findings generalize beyond SparkLM" | Replication on public datasets (prediction) and multi-site studies (outcomes) (GR-20) | **NOT PERMITTED** |
| C18 | "The contribution is novel" | Dedicated prior-art search (GR-04: overlaps CAT screening, Jewsbury 2026, S2A3, RiPPLE, Questioner) | **NOT PERMITTED** without a new search (Consensus requires owner sign-in; none run in this unit) |
| C19 | Descriptive usage ("N learners used SparkLM") | Counts, privacy-safe | Permitted only with small-cell care; currently N = 5 |

---

## 15. Owner decisions needed [OWNER]

| ID | Decision | Needed before |
|---|---|---|
| OD-R1 | α_FA, α_FR, α_V, α_C and confidence c; per-item vs bank-level guarantee — **fixed and pre-registered before the R1 campaign** | R1 |
| OD-R2 | Budget and authorization for an FA/FR Judge0 campaign beyond the 180-submission certification (see §5.4 arithmetic) | R1 |
| OD-R3 | Which questions/languages first (all five languages remain required; order only) | R1 |
| OD-R4 | Who is the independent second human reviewer for spec grounding (G3b/G5); whether an LLM may serve as the second formalizer and which model family (not Gemini until GR-143 is closed: rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation) | R0/R1 |
| OD-R5 | Pre-registration venue and format | R0 |
| OD-R6 | Permission to download CodeWorkout / FalconCode (GR-44) | R0 (prediction work) |
| OD-R7 | Ethics route (institution / board) and jurisdiction(s) | R2/R3 |
| OD-R8 | Consent model, minors policy, retention period, research-ID key custody | R2 |
| OD-R9 | Whether data of the 5 existing learners may ever be used (retrospective consent or exclusion) | R2 |
| OD-R10 | Authorize `PolicyDecision` logging at ε = 0 | R2 |
| OD-R11 | Authorize randomization: ε, k_max, π_floor, safe-set definition (GR-40) | R4 |
| OD-R12 | Primary distal outcome, delay interval, and smallest educationally important effect (δ, Δ) | R3 |
| OD-R13 | Which subgroups (non-sensitive only, or demographic with consent); which fairness criterion is prioritized when calibration and error-rate parity conflict | R3 |
| OD-R14 | Whether to seek partner classes/institutions (required for any learning-outcome claim at feasible power, §12.7) | R4/R5 |
| OD-R15 | Minimum per-stratum n for reporting calibration; small-cell suppression threshold k_min | R3 |

---

## 16. Proposed register candidates (for the lead to number; not added by Agent F)

- **Unexposed-fault mass unestimated.** GR-33 is stated but no estimator is planned; §5.6 proposes exhaustive small-domain testing and capture–recapture as sensitivity indicators.
- **α not yet pre-registered.** If α is chosen after seeing the R1 supply curve, certification thresholds are fitted to the data.
- **No research consent or governance framework; existing 5 learners not consented** (§13).
- **Isomorph parallel-form equivalence unvalidated**, per language (§3.3, §8.1).
- **Misclassification-aware likelihood ignores uncertainty in fa_i/fr_i** (§7.4).
- **OPE logging lacks language/runtime/certification-version fields** in the Round 2.1 schema (§11.2).

---

## 17. IEEE REVIEWER ATTACK — METHODOLOGY GAP AUDIT

1. **There is no data, so this is a design with no empirical anchor.** Every sample size rests on [ASSUMPTION] inputs (δ = 0.30, ρ = 0.15–0.20, τ² = 0.01, T = 40). Plausible alternative inputs change N several-fold. A reviewer will ask why these values were chosen; the honest answer is "for illustration".
2. **Feasibility is doubtful at SparkLM's scale.** The smallest credible learning study needs ≈ 46–48 consenting learners plus certified isomorph pools in every language used; an RCT needs hundreds. With 5 learners, every learning-outcome claim depends on partners who do not exist yet, and partners bring site clustering and governance burdens.
3. **The fault-exposure limit (GR-33) is only bracketed, not solved.** Capture–recapture assumes the exposure channels are independent, but both derive from the same specification; a common-mode misreading violates exactly that assumption and biases the estimate downward. Measured FA stays a lower bound.
4. **The prevalence of common-mode specification errors (GR-31) remains unmeasurable.** E-Q8 measures sensitivity to *seeded* defect classes chosen by us; unseeded classes and real prevalence are unknown. G8 (learner disagreement) needs learners.
5. **Independence is asserted by process, not proven.** In a single-developer project, "independent reviewer" may be the same person under another account (GR-106, GR-134, GR-153). An LLM second formalizer shares training-data misconceptions with an LLM-assisted author.
6. **Fault-family definition is circular.** Families are defined by failure signatures on the authority input pool, the same pool whose adequacy is being measured; a different pool gives different families and different bounds.
7. **Surrogate faults may not represent learner faults** (GR-09). Mutants and LLM faults have unknown coupling to real CS1 mistakes; LLM generation is prone to mode collapse; ability-dependent faults (near-miss programs from weaker learners) may be under-represented, so FA may be worst exactly for the learners who most need correct feedback.
8. **Supply versus rigour conflict (GR-48).** F_min = 59 families per cell at α = 0.05 across five languages may make most simple items uncertifiable, starving the adaptive policy; relaxing α to rescue supply after seeing the supply curve would be fitting the threshold to the data. The plan requires pre-registration, but the owner has not yet fixed α.
9. **Surrogate validation needs several randomized contrasts.** SparkLM is unlikely to run more than one or two; treatment-level surrogacy will remain weak, and the surrogate paradox cannot be excluded.
10. **Subgroup calibration conflicts with data minimization.** Fairness assessment needs demographic data that consent and minimization may rule out; with tiny strata, calibration estimates are noise, and suppression rules will hide most cells.
11. **OPE answers a narrow question.** With restricted support sets, OPE evaluates restricted target policies only; deterministic history (ε = 0 so far) supports no comparison at all.
12. **Isomorph equivalence and cross-language measurement invariance are unvalidated.** A delayed post-test in Java and one in Python may not measure the same construct; outcome differences could be language-measurement artefacts.
13. **Runtime drift.** Certification is bound to old Judge0 runtimes (Node 12.14.0, OpenJDK 13.0.1, GCC 9.2.0, Python 3.11.2) [PRIOR REPORT §8]; a provider upgrade invalidates bounds and makes longitudinal studies span multiple runtimes.
14. **Uncertainty in fa_i/fr_i is ignored downstream.** The misclassification-aware likelihood plugs in point values; certified bounds are upper bounds, not estimates; using them as estimates double-counts conservatism or hides variance.
15. **Simulation evidence for method choice is synthetic.** The Round 2.1 coverage table that motivates the representative-per-family bound used Beta-Bernoulli clustering; real fault populations may be heavier-tailed (Liu's per-problem prevalence pattern).
16. **Citations for the standard methods named here (design effect, GEE sandwich corrections, Wilson, Clopper–Pearson, capture–recapture, Prentice, Liao et al. MRT, Browne pilot-SD practice, calibration/fairness impossibility) were not re-verified in this unit** (no network calls allowed). They must be checked against primary sources before any publication (GR-25 pattern); Consensus would help and needs the owner to sign in through the supported interface.
17. **Governance is undesigned and partly blocked by open security gaps.** Research data must not flow through n8n, Gemini or Sentry until GR-16, GR-59 and GR-76 are resolved and GR-143 is closed (rotation owner-confirmed complete 2026-12-12; old-key deletion and the Render update await owner confirmation); the jurisdiction and ethics route are unknown; append-only evidence tables conflict with deletion on withdrawal.
18. **Researcher degrees of freedom in this plan itself.** Many choices remain [POLICY] (α, c, strata, k_min, delay, ε). Until they are fixed in a dated pre-registration, the plan leaves room for post-hoc choices. It reduces the risk; it does not remove it.

**Bottom line:** this plan makes later claims *defensible in method*; it produces no evidence. Every educational claim in §14 (C1–C18) is currently **not permitted**; only scoped local engineering facts (C0) and conditional simulation statements (C5) may be stated.
