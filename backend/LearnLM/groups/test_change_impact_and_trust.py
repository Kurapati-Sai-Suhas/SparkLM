"""
Change impact and derived trust (D-core Phase 3). Pure.

The change-impact engine classifies a change from a structured diff — a
human's "editorial" label cannot downgrade a semantic change — and maps it
to what happens to each trust dimension. The derivation computes five
separate dimensions from evidence, and nothing it computes can be ELIGIBLE
while the policy is uncalibrated.
"""

from datetime import datetime, timedelta, timezone

import pytest

from groups import change_impact as ci
from groups import trust_derivation as td

LANGS = ("python", "javascript", "java", "c", "cpp")


def base_view(**overrides):
    view = {
        "spec_core": {"kind": "function", "comparator": "exact"},
        "narrative": "Given a list of numbers, return their total.",
        "cases": [{"id": "h1"}],
        "starters": {lang: f"s-{lang}" for lang in LANGS},
        "harnesses": {lang: f"h-{lang}" for lang in LANGS},
        "generator": "g1",
        "references": {"python": "r1"},
        "runtimes": {lang: f"rt-{lang}" for lang in LANGS},
        "educational": {"objective": "loops"},
    }
    view.update(overrides)
    return view


# ═════════════════════════════════════════════════════════════
# Classification
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("overrides,expected", [
    ({"narrative": "Given a list of numbers, please return their total."},
     [ci.EDITORIAL]),
    ({"narrative": "Given a list of numbers, return their total, ignoring "
                   "negatives."}, [ci.CANONICAL]),
    ({"narrative": "Given a list of 5 numbers, return their total."},
     [ci.CANONICAL]),
    ({"narrative": "Given a sorted list of numbers, return their total."},
     [ci.CANONICAL]),
    ({"spec_core": {"kind": "function", "comparator": "unordered"}},
     [ci.CANONICAL]),
    ({"cases": [{"id": "h1"}, {"id": "h2"}]}, [ci.TEST_SUITE]),
    ({"starters": {**base_view()["starters"], "java": "s2"}},
     [ci.LANGUAGE_BINDING]),
    ({"harnesses": {**base_view()["harnesses"], "c": "h2"}}, [ci.HARNESS]),
    ({"generator": "g2"}, [ci.HARNESS]),
    ({"runtimes": {**base_view()["runtimes"], "java": "rt2"}}, [ci.RUNTIME]),
    ({"references": {"python": "r2"}}, [ci.REFERENCE]),
    ({"educational": {"objective": "recursion"}}, [ci.EDUCATIONAL_METADATA]),
    ({"legacy_content": "new"}, [ci.CANONICAL]),
    ({"legacy_contract": "v2"}, [ci.CANONICAL]),
])
def test_each_change_is_classified_from_the_diff(overrides, expected):
    assert ci.classify(base_view(), base_view(**overrides)).classes == \
        expected


def test_no_change_has_no_class():
    assert ci.classify(base_view(), base_view()).classes == []


def test_several_changes_yield_several_classes_in_a_fixed_order():
    report = ci.classify(base_view(), base_view(
        cases=[], generator="g2", educational={}))
    assert report.classes == [ci.HARNESS, ci.TEST_SUITE,
                              ci.EDUCATIONAL_METADATA]


@pytest.mark.parametrize("old,new,semantic", [
    ("Return the sum.", "Please return the sum.", False),
    # Conservative by design: "sum" -> "total" reads editorial, but "sum" is
    # a meaning-bearing word, and a false "semantic" only costs a review.
    ("Return the sum.", "Return the total.", True),
    ("Return the sum.", "Return  the sum!", True),          # "!" operator
    ("Return the sum.", "Return the sum of at least two.", True),
    ("Return x.", "Return x when n <= 3.", True),
    ("Find the path.", "Find a path.", False),
    ("Find the path.", "Find any path.", True),
    ("Count items.", "Count unique items.", True),
])
def test_narrative_semantics(old, new, semantic):
    assert ci.narrative_change_is_semantic(old, new)[0] == semantic


def test_a_claimed_editorial_change_cannot_hide_a_semantic_one():
    report = ci.classify(
        base_view(), base_view(narrative="Given a list of numbers, return "
                                         "their total modulo 7."),
        claimed=ci.EDITORIAL)
    assert report.classes == [ci.CANONICAL]
    assert report.claim_rejected


def test_a_correct_editorial_claim_is_not_flagged():
    report = ci.classify(base_view(), base_view(
        narrative="Given a list of numbers, compute and return their "
                  "total."), claimed=ci.EDITORIAL)
    assert report.classes == [ci.EDITORIAL] and not report.claim_rejected


# ═════════════════════════════════════════════════════════════
# Actions
# ═════════════════════════════════════════════════════════════

def actions_for(overrides, reference_languages=("python",)):
    return ci.actions(ci.classify(base_view(), base_view(**overrides)),
                      LANGS, reference_languages)


def test_editorial_preserves_technical_trust_and_asks_for_review():
    act = actions_for({"narrative": "Given a list of numbers, please "
                                    "return their total."})
    assert act["correctness"] == ci.PRESERVE
    assert set(act["certification"].values()) == {ci.PRESERVE}
    assert act["educational"] == ci.REVIEW


def test_canonical_invalidates_everything():
    act = actions_for({"spec_core": {"kind": "operations"}})
    assert act["correctness"] == ci.INVALIDATE
    assert set(act["certification"].values()) == {ci.INVALIDATE}


def test_a_starter_change_retests_only_its_language():
    act = actions_for({"starters": {**base_view()["starters"], "java": "x"}})
    assert act["correctness"] == ci.PRESERVE
    assert act["certification"]["java"] == ci.RETEST
    assert {v for k, v in act["certification"].items() if k != "java"} == \
        {ci.PRESERVE}


def test_a_runtime_change_on_the_reference_language_retests_correctness():
    on_reference = actions_for({"runtimes": {**base_view()["runtimes"],
                                             "python": "rt2"}})
    elsewhere = actions_for({"runtimes": {**base_view()["runtimes"],
                                          "c": "rt2"}})
    assert on_reference["correctness"] == ci.RETEST
    assert elsewhere["correctness"] == ci.PRESERVE
    assert elsewhere["certification"]["c"] == ci.RETEST


def test_a_suite_change_invalidates_correctness_and_retests_every_language():
    act = actions_for({"cases": []})
    assert act["correctness"] == ci.INVALIDATE
    assert set(act["certification"].values()) == {ci.RETEST}


def test_a_reference_change_invalidates_correctness_only():
    act = actions_for({"references": {"python": "r9"}})
    assert act["correctness"] == ci.INVALIDATE
    assert set(act["certification"].values()) == {ci.PRESERVE}


def test_the_most_severe_action_wins():
    act = actions_for({"starters": {**base_view()["starters"], "c": "x"},
                       "spec_core": {"kind": "x"}})
    assert act["certification"]["c"] == ci.INVALIDATE


# ═════════════════════════════════════════════════════════════
# Derived trust
# ═════════════════════════════════════════════════════════════

ADEQUATE = {"policy_version": td.POLICY["version"], "verdict": "PASS",
            "validator_self_test": {"pass": 6, "fail": 0}}


CERTIFIED_AT = datetime(2026, 10, 1, tzinfo=timezone.utc)
RAN_AT = datetime(2026, 10, 2, tzinfo=timezone.utc)
#: The binding every helper run is carried by, certified before it ran.
CERTIFIED = {("python", 7): CERTIFIED_AT}


def run(case, source, digest="d1", status="SUCCESS", language="python",
        runtime=7, at=RAN_AT):
    return {"case_id": case, "source_class": source, "output_digest": digest,
            "status": status, "language": language,
            "runtime_identity_id": runtime, "executed_at": at}


def correctness(case_ids, expected, runs, adequacy, certified=CERTIFIED):
    return td.canonical_correctness(case_ids, expected, runs, adequacy,
                                    certified_bindings=certified)


def two_sources(case="c1", first="H", second="B", digest="d1"):
    # Two DISTINCT executions per source: different times.
    later = RAN_AT + timedelta(hours=1)
    return [run(case, first, digest), run(case, first, digest, at=later),
            run(case, second, digest), run(case, second, digest, at=later)]


def test_a_legacy_snapshot_is_not_canonical():
    assert correctness(None, {}, [], ADEQUATE).state == \
        td.NOT_CANONICAL


def test_two_agreeing_independent_sources_and_adequacy_verify():
    derived = correctness(["c1"], {"c1": "d1"}, two_sources(),
                          ADEQUATE)
    assert derived.state == td.VERIFIED, derived.reasons


@pytest.mark.parametrize("runs,fragment", [
    (two_sources(first="H", second="H"), "agreeing independent"),
    (two_sources(first="B", second="P"), "no human-authored"),
    (two_sources(first="H", second="L"), "agreeing independent"),
    (two_sources(first="L", second="L"), "agreeing independent"),
    (two_sources()[:3], "agreeing independent"),            # one run of B
    (two_sources(digest="dX"), "disagrees"),
    ([run("c1", "H", "d1"), run("c1", "H", "d2")] + two_sources()[2:],
     "nondeterministic"),
    ([run(c["case_id"], c["source_class"], status="ERROR")
      for c in two_sources()], "agreeing independent"),
])
def test_correctness_refuses_weak_or_correlated_evidence(runs, fragment):
    derived = correctness(["c1"], {"c1": "d1"}, runs, ADEQUATE)
    assert derived.state == td.UNVERIFIED
    assert any(fragment in r for r in derived.reasons), derived.reasons


def test_every_case_needs_its_own_confirmation():
    derived = correctness(["c1", "c2"], {"c1": "d1", "c2": "d2"},
                          two_sources("c1"), ADEQUATE)
    assert derived.state == td.UNVERIFIED
    assert any("case c2" in r for r in derived.reasons)


@pytest.mark.parametrize("adequacy,fragment", [
    (None, "no adequacy report"),
    ({**ADEQUATE, "policy_version": "old"}, "policy"),
    ({**ADEQUATE, "verdict": "FAIL"}, "did not pass"),
    ({**ADEQUATE, "validator_self_test": {"fail": 1}}, "self-test"),
])
def test_correctness_needs_a_current_passing_adequacy_report(adequacy,
                                                             fragment):
    derived = correctness(["c1"], {"c1": "d1"}, two_sources(),
                          adequacy)
    assert derived.state == td.UNVERIFIED
    assert any(fragment in r for r in derived.reasons)


def test_a_checker_graded_case_needs_checker_acceptance():
    accepted = [dict(r, checker_accepted=True) for r in two_sources()]
    rejected = [dict(r, checker_accepted=False) for r in two_sources()]
    assert correctness(["c1"], {"c1": None}, accepted,
                       ADEQUATE).state == td.VERIFIED
    assert correctness(["c1"], {"c1": None}, rejected,
                       ADEQUATE).state == td.UNVERIFIED


@pytest.mark.parametrize("certified,runs,fragment", [
    # T6: a binding certified AFTER the run did not carry it faithfully.
    ({("python", 7): RAN_AT + timedelta(days=1)}, two_sources(),
     "not produced through a binding certified"),
    # T3: a run on another runtime than the one its binding is certified on.
    (CERTIFIED, [dict(r, runtime_identity_id=8) for r in two_sources()],
     "not produced through a binding certified"),
    # A run with no recorded runtime proves nothing about its carriage.
    (CERTIFIED, [dict(r, runtime_identity_id=None) for r in two_sources()],
     "not produced through a binding certified"),
    # Another language's binding is not certified at all.
    (CERTIFIED, [dict(r, language="java") for r in two_sources()],
     "not produced through a binding certified"),
    # No certified binding anywhere: fail closed.
    (None, two_sources(), "not produced through a binding certified"),
])
def test_only_evidence_carried_by_a_binding_certified_beforehand_counts(
        certified, runs, fragment):
    derived = td.canonical_correctness(["c1"], {"c1": "d1"}, runs, ADEQUATE,
                                       certified_bindings=certified)
    assert derived.state == td.UNVERIFIED
    assert any(fragment in r for r in derived.reasons), derived.reasons


def probe(name, outcome="PASS", case="", runtime=7, harness="h",
          generator="g"):
    return {"probe": name, "case_id": case, "outcome": outcome,
            "harness_digest": harness, "generator_digest": generator,
            "runtime_identity_id": runtime}


FULL = [probe("ROUND_TRIP", case="c1"), probe("ROUND_TRIP", case="c2"),
        probe("NEGATIVE_PROBE"), probe("STARTER_COMPILE")]


def certify(evidence, **overrides):
    kwargs = dict(harness_digest="h", generator_digest="g",
                  runtime_identity_id=7, risk_tier=1)
    kwargs.update(overrides)
    return td.language_certification(True, [], evidence, ["c1", "c2"],
                                     **kwargs)


def test_complete_probes_on_the_runtime_certify():
    assert certify(FULL).state == td.CERTIFIED


def test_certification_dates_from_the_last_requirement_met():
    day = [datetime(2026, 10, d, tzinfo=timezone.utc) for d in range(1, 6)]
    evidence = [dict(FULL[0], created_at=day[0]),
                dict(FULL[0], created_at=day[3]),       # a re-run, later
                dict(FULL[1], created_at=day[1]),
                dict(FULL[2], created_at=day[2]),
                dict(FULL[3], created_at=day[0])]
    derived = certify(evidence)
    assert derived.state == td.CERTIFIED
    # The earliest pass of each requirement, and the latest of those.
    assert derived.since == day[2]


@pytest.mark.parametrize("evidence,overrides,state", [
    (FULL[1:], {}, td.NOT_CERTIFIED),                       # a case missing
    (FULL[:3], {}, td.NOT_CERTIFIED),                       # no compile
    (FULL[:2] + FULL[3:], {}, td.NOT_CERTIFIED),            # no negative
    (FULL, {"runtime_identity_id": 8}, td.NOT_CERTIFIED),   # other runtime
    (FULL, {"harness_digest": "h2"}, td.NOT_CERTIFIED),     # other harness
    (FULL, {"generator_digest": "g2"}, td.NOT_CERTIFIED),   # new generator
    (FULL, {"risk_tier": 3}, td.NOT_CERTIFIED),             # no reference
    (FULL + [probe("ROUND_TRIP", "FAIL", "c1")], {}, td.FAILED),
    ([dict(p, outcome="BLOCKED") for p in FULL], {}, td.NOT_CERTIFIED),
    (FULL, {"runtime_identity_id": None}, td.NOT_CERTIFIED),
])
def test_certification_is_bound_to_runtime_harness_and_generator(
        evidence, overrides, state):
    assert certify(evidence, **overrides).state == state


def test_an_unsupported_language_is_never_certified():
    derived = td.language_certification(False, ["C has no classes"], FULL,
                                        ["c1"], harness_digest="h",
                                        generator_digest="g",
                                        runtime_identity_id=7, risk_tier=1)
    assert derived.state == td.UNSUPPORTED and derived.reasons


def test_educational_readiness_needs_an_accepted_complete_rubric():
    keys = ("clarity", "objective_alignment")
    now = datetime(2026, 10, 4, tzinfo=timezone.utc)
    full = {k: True for k in keys}
    assert td.educational_readiness([], keys).state == td.NOT_REVIEWED
    assert td.educational_readiness([{"decision": "ACCEPT", "rubric": full,
                                      "created_at": now}], keys).state == \
        td.READY
    assert td.educational_readiness([{"decision": "ACCEPT",
                                      "rubric": {"clarity": True},
                                      "created_at": now}], keys).state == \
        td.NOT_READY
    later = now + timedelta(days=1)
    assert td.educational_readiness([
        {"decision": "ACCEPT", "rubric": full, "created_at": now},
        {"decision": "REVISE", "rubric": full, "created_at": later}],
        keys).state == td.NOT_READY


def _all_good(**overrides):
    kwargs = dict(
        published=True, is_current=True,
        correctness=td.Derived(td.VERIFIED),
        certification=td.Derived(td.CERTIFIED),
        assurance=td.Derived("PINNED"),
        educational=td.Derived(td.READY))
    kwargs.update(overrides)
    return kwargs


def test_nothing_is_eligible_while_the_policy_is_uncalibrated():
    derived = td.adaptive_eligibility(**_all_good())
    assert derived.state == td.NOT_ELIGIBLE
    assert any("not calibrated" in r for r in derived.reasons)
    assert td.POLICY["calibrated"] is False


def test_with_a_calibrated_policy_every_dimension_is_required():
    policy = {**td.POLICY, "calibrated": True}
    assert td.adaptive_eligibility(**_all_good(), policy=policy).state == \
        td.ELIGIBLE
    for key, bad in (("published", False), ("is_current", False),
                     ("correctness", td.Derived(td.UNVERIFIED)),
                     ("certification", td.Derived(td.NOT_CERTIFIED)),
                     ("assurance", td.Derived("MONITORED")),
                     ("educational", td.Derived(td.NOT_REVIEWED))):
        assert td.adaptive_eligibility(**_all_good(**{key: bad}),
                                       policy=policy).state == \
            td.NOT_ELIGIBLE, key


def test_monitored_assurance_is_not_allowed_until_a_person_decides():
    """Decision H6: until then only PINNED satisfies the policy."""
    assert td.POLICY["allowed_assurance"] == ("PINNED",)


def test_a_duplicated_evidence_row_is_one_execution_not_two():
    # Red-team attack 18: copy each source's single run. Two ROWS, one RUN
    # each, so neither source meets "two deterministic runs".
    copied = [run("c1", "H"), run("c1", "H"), run("c1", "B"), run("c1", "B")]
    derived = correctness(["c1"], {"c1": "d1"}, copied, ADEQUATE)
    assert derived.state == td.UNVERIFIED
    assert any("agreeing independent" in r for r in derived.reasons)
