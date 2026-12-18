"""
QP-G91 (lead): GR-141 content-address properties and GR-139 cross-language
behaviour, on the LOCAL STAND-IN only (never Judge0 evidence).

GR-141: a certification header binds seven digests plus the reference it
measured. Each property changes ONE input and checks that exactly the
affected (version, language) certifications are excluded, and that an
unrelated change (statement narrative) excludes nothing.

GR-139: the concrete cross-language differences QP-G90's probes found,
pinned against the real generated harnesses and local toolchains.
"""
import pytest

from groups import canonical_grading, certification
from groups import trust_derivation as td
from groups.canonical import bindings
from groups.canonical import spec as sp
from groups.models import ReferenceSolution
from groups import test_qpg90_canonical_lifecycle as _p5
from groups.test_qpg90_canonical_lifecycle import (
    CASES, add_reference, certify, record, spec_json, standin,
    toolchain_blocker,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _p5.people
question = _p5.question

PAIR = ("python", "java")


def _state(version, language):
    return td.certification_state(version, language, standin(language))


@pytest.fixture
def certified_pair(question, people, tmp_path):
    for language in PAIR:
        if toolchain_blocker(language):
            pytest.skip(toolchain_blocker(language))
    v1 = record(question, people, tmp_path)
    for language in PAIR:
        add_reference(question, people, language)
        certify(v1, people, language)
        assert _state(v1, language).state == td.CERTIFIED
    return v1


# ═════════════════════════════════════════════════════════════
# GR-141: one changed input → exactly the affected certifications
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_narrative_only_change_reuses_every_certification(
        certified_pair, question, people, tmp_path):
    """Not graded content: v2 reuses v1's headers by content address."""
    v2 = record(question, people, tmp_path, name="v2", spec=spec_json(
        narrative="Count the entries that equal target (reworded)."))
    assert v2.pk != certified_pair.pk
    for language in PAIR:
        assert _state(v2, language).state == td.CERTIFIED, language


@pytest.mark.django_db
def test_a_suite_change_stales_every_language(
        certified_pair, question, people, tmp_path):
    v2 = record(question, people, tmp_path, name="v2",
                spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    for language in PAIR:
        state = _state(v2, language)
        assert state.state == td.NOT_CERTIFIED, language
        # QP-G94 (GR-150 / E-07): v1's header measured OTHER content, so v2
        # has NO certification (it was never certified), not a stale one.
        assert state.code == td.NO_CERTIFICATION, state.reasons
        assert td.reason_codes(state.reasons) == [td.NO_CERTIFICATION]
    # v1's own certifications are untouched.
    for language in PAIR:
        assert _state(certified_pair, language).state == td.CERTIFIED


@pytest.mark.django_db
@pytest.mark.parametrize("target", ["wire_contract", "grader_digest"])
def test_a_global_digest_change_stales_every_language(
        certified_pair, monkeypatch, target):
    if target == "wire_contract":
        monkeypatch.setattr(certification, "CANONICAL_WIRE_CONTRACT",
                            "canonical-test-other")
    else:
        monkeypatch.setattr(canonical_grading, "grader_digest",
                            lambda: "f" * 64)
    for language in PAIR:
        state = _state(certified_pair, language)
        assert state.state == td.NOT_CERTIFIED, (target, language)
        assert any(f"{target} changed" in r for r in state.reasons), \
            state.reasons


@pytest.mark.django_db
def test_a_reference_change_stales_only_that_language(
        certified_pair, question, people):
    old = ReferenceSolution.objects.get(question=question, language="java",
                                        is_active=True)
    ReferenceSolution.objects.filter(pk=old.pk).update(is_active=False)
    add_reference(question, people, "java")        # same source, new row
    assert _state(certified_pair, "java").state == td.NOT_CERTIFIED
    assert _state(certified_pair, "python").state == td.CERTIFIED


@pytest.mark.django_db
def test_a_generator_change_stales_only_that_language(
        certified_pair, monkeypatch):
    real = bindings.generator_digest

    def changed(language=None):
        digest = real(language)
        return ("0" * 64) if language == "python" else digest

    monkeypatch.setattr(bindings, "generator_digest", changed)
    assert _state(certified_pair, "python").state == td.NOT_CERTIFIED
    assert _state(certified_pair, "java").state == td.CERTIFIED


# ═════════════════════════════════════════════════════════════
# GR-139: cross-language behaviour on the generated harnesses
# ═════════════════════════════════════════════════════════════

def _spec(cases=CASES, returns="int32", params=None):
    obj = spec_json(cases=cases)
    if params is not None:
        obj["kind"]["signature"]["params"] = params
    obj["kind"]["signature"]["returns"] = returns
    return sp.parse_spec(obj)


def _run(spec, language, code, index=0):
    blocker = toolchain_blocker(language)
    if blocker:
        pytest.skip(blocker)
    _starter, harness = bindings.generate(spec.kind, language)
    return canonical_grading.run_case(spec, spec.cases[index], harness,
                                      language, code,
                                      certification.LocalRunner())


def test_a_java_learner_import_line_is_stripped_and_still_accepted():
    result = _run(_spec(), "java", _p5.REFERENCES["java"])
    assert result.outcome == canonical_grading.ACCEPTED, result


def test_a_c_learner_main_is_a_compile_error_never_accepted():
    code = _p5.REFERENCES["c"] + "int main(void) { return 0; }\n"
    result = _run(_spec(), "c", code)
    assert result.outcome != canonical_grading.ACCEPTED, result
    assert result.outcome != canonical_grading.PROVIDER, result


@pytest.mark.parametrize("language", ["java", "c", "cpp"])
def test_a_default_valued_stub_passes_a_zero_case_but_not_the_suite(
        language):
    """Why the negative probe needs non-default answers (QP-G90 P1)."""
    spec = _spec()
    starter, _h = bindings.generate(spec.kind, language)
    zero = next(i for i, c in enumerate(spec.cases) if c.expected == 0)
    nonzero = next(i for i, c in enumerate(spec.cases) if c.expected != 0)
    assert _run(spec, language, starter, zero).outcome \
        == canonical_grading.ACCEPTED
    assert _run(spec, language, starter, nonzero).outcome \
        != canonical_grading.ACCEPTED


@pytest.mark.parametrize("language", ["python", "java", "c", "cpp"])
def test_int32_extremes_round_trip_in_every_typed_language(language):
    spec = _spec()
    extremes = [i for i, c in enumerate(spec.cases)
                if c.expected == 1 and i in (6, 7)]
    for index in extremes:
        result = _run(spec, language, _p5.REFERENCES[language], index)
        assert result.outcome == canonical_grading.ACCEPTED, (language,
                                                               result)


def test_javascript_int64_returns_stay_unsupported_d5():
    spec = _spec(returns="int64")
    supported, reasons = spec.language_support()["javascript"]
    assert not supported and reasons
    for language in ("python", "java", "c", "cpp"):
        assert spec.language_support()[language][0], language
