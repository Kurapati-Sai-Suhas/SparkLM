"""
Change impact (D-core Phase 3). PURE.

What did a change touch, and what does that mean for trust? Computed from a
STRUCTURED DIFF of two version views — never from a label a person attaches.
Someone can claim a change is "editorial"; the engine decides, and a claim
that disagrees with the diff is recorded as rejected.

── Change classes ──────────────────────────────────────────────────────────

    EDITORIAL             only the free-text narrative changed, and none of
                          the changed words carry meaning (numbers,
                          operators, quantifiers, ordering, bounds ...)
    CANONICAL             what the problem MEANS: kind, signature, types,
                          comparator, output order, constraints, limits, the
                          structured I/O description or examples — or a
                          narrative change that touches meaning. For a
                          legacy snapshot every statement or contract change
                          is CANONICAL: the legacy statement mixes examples
                          and constraints into prose, so it cannot be split
    LANGUAGE_BINDING      a language's starter
    HARNESS               a language's harness, or the harness generator
    RUNTIME               the runtime identity a language runs on
    TEST_SUITE            the cases
    REFERENCE             a reference implementation
    EDUCATIONAL_METADATA  objective, knowledge components, difficulty prior

── What each means (the D-core gate matrix) ────────────────────────────────

    PRESERVE < STALE < RETEST < REVIEW < INVALIDATE

    class                 correctness       certification     educational
    EDITORIAL             PRESERVE          PRESERVE          REVIEW
    CANONICAL             INVALIDATE        INVALIDATE        REVIEW
    LANGUAGE_BINDING      PRESERVE          RETEST (that L)   PRESERVE
    HARNESS               PRESERVE*         RETEST (that L)   PRESERVE
    RUNTIME               PRESERVE*         RETEST (that L)   PRESERVE
    TEST_SUITE            INVALIDATE        RETEST (all)      REVIEW
    REFERENCE             INVALIDATE        PRESERVE          REVIEW
    EDUCATIONAL_METADATA  PRESERVE          PRESERVE          REVIEW

    * RETEST when the affected language is the canonical reference's
      language: the evidence was produced through that harness and runtime.
"""

import json
import re
from dataclasses import dataclass, field

EDITORIAL = "EDITORIAL"
CANONICAL = "CANONICAL"
LANGUAGE_BINDING = "LANGUAGE_BINDING"
HARNESS = "HARNESS"
RUNTIME = "RUNTIME"
TEST_SUITE = "TEST_SUITE"
REFERENCE = "REFERENCE"
EDUCATIONAL_METADATA = "EDUCATIONAL_METADATA"
CLASSES = (EDITORIAL, CANONICAL, LANGUAGE_BINDING, HARNESS, RUNTIME,
           TEST_SUITE, REFERENCE, EDUCATIONAL_METADATA)

PRESERVE, STALE, RETEST, REVIEW, INVALIDATE = (
    "PRESERVE", "STALE", "RETEST", "REVIEW", "INVALIDATE")
_SEVERITY = {PRESERVE: 0, STALE: 1, RETEST: 2, REVIEW: 3, INVALIDATE: 4}

#: Words whose change can alter what a statement means. Matched as whole,
#: lowercased words of the narrative diff. "at" and "to" are deliberately
#: absent (they appear in almost every sentence); "at least" / "up to" are
#: caught by "least" / "up".
SEMANTIC_WORDS = frozenset("""
not no never none nor without except unless only exactly least most less
more fewer greater smaller larger smallest largest minimum maximum min max
inclusive exclusive between within under over above below up strictly
sorted unsorted ascending descending increasing decreasing nondecreasing
nonincreasing order ordered any all each every some unique distinct duplicate
duplicates repeated empty null nil negative positive zero nonzero odd even
modulo mod integer integers float decimal string strings array arrays list
lists index indices indexed first last return returns returned output
outputs input inputs length size count sum product ignore ignoring ignored
skip skipping exclude excluding excluded include including included remove
removing removed except instead otherwise case sensitive insensitive
""".split())

_SEMANTIC_CHARS = re.compile(r"[0-9<>=+\-*/%^!&|]")
_WORD = re.compile(r"[A-Za-z]+|[0-9]+|[^\sA-Za-z0-9]")


@dataclass
class ChangeReport:
    classes: list
    #: class -> the view fields that produced it
    fields: dict = field(default_factory=dict)
    #: class -> languages affected (for per-language classes)
    languages: dict = field(default_factory=dict)
    claim: str = ""
    claim_rejected: bool = False
    notes: list = field(default_factory=list)

    def to_json(self):
        return {"classes": list(self.classes),
                "fields": {k: sorted(v) for k, v in self.fields.items()},
                "languages": {k: sorted(v) for k, v in self.languages.items()},
                "claim": self.claim, "claim_rejected": self.claim_rejected,
                "notes": list(self.notes)}


def _same(a, b):
    return json.dumps(a, sort_keys=True, default=str) == \
        json.dumps(b, sort_keys=True, default=str)


def _tokens(text):
    return _WORD.findall((text or "").lower())


def narrative_change_is_semantic(old, new):
    """
    Whether the words that differ between two narratives can carry meaning.

    A multiset diff of tokens: anything added or removed that is a digit, an
    operator character or a `SEMANTIC_WORDS` word makes the change semantic.
    Conservative by construction — a false "semantic" costs a review, a
    false "editorial" would preserve trust over a changed problem.
    """
    old_tokens, new_tokens = _tokens(old), _tokens(new)
    changed = []
    remaining = list(new_tokens)
    for token in old_tokens:
        if token in remaining:
            remaining.remove(token)
        else:
            changed.append(token)
    changed.extend(remaining)
    for token in changed:
        # Plurals of a meaning-bearing word carry its meaning ("negatives").
        stems = {token, token[:-1] if token.endswith("s") else token,
                 token[:-2] if token.endswith("es") else token}
        if stems & SEMANTIC_WORDS or _SEMANTIC_CHARS.search(token):
            return True, token
    return False, ""


def _diff_mapping(old, new):
    """Keys whose values differ between two {language: digest} maps."""
    old, new = old or {}, new or {}
    return {key for key in set(old) | set(new) if old.get(key) != new.get(key)}


def classify(old, new, claimed=None):
    """
    The `ChangeReport` for moving from view `old` to view `new`.

    A view is a dict with any of: spec_core, narrative, cases,
    legacy_content, legacy_contract, starters, harnesses, generator,
    references, runtimes, educational (see `question_versions.view`).
    """
    report = ChangeReport(classes=[], claim=claimed or "")

    def add(cls, name, languages=()):
        report.fields.setdefault(cls, set()).add(name)
        if languages:
            report.languages.setdefault(cls, set()).update(languages)

    if not _same(old.get("spec_core"), new.get("spec_core")):
        add(CANONICAL, "spec_core")
    if not _same(old.get("legacy_contract"), new.get("legacy_contract")):
        add(CANONICAL, "legacy_contract")
    if not _same(old.get("legacy_content"), new.get("legacy_content")):
        add(CANONICAL, "legacy_content")
        report.notes.append("a legacy statement mixes prose, examples and "
                            "constraints, so any change to it is CANONICAL")
    if not _same(old.get("narrative"), new.get("narrative")):
        semantic, token = narrative_change_is_semantic(old.get("narrative"),
                                                       new.get("narrative"))
        if semantic:
            add(CANONICAL, "narrative")
            report.notes.append(f"the narrative change touches meaning "
                                f"({token!r})")
        else:
            add(EDITORIAL, "narrative")
    if not _same(old.get("cases"), new.get("cases")):
        add(TEST_SUITE, "cases")
    for name, cls in (("starters", LANGUAGE_BINDING), ("harnesses", HARNESS),
                      ("references", REFERENCE), ("runtimes", RUNTIME)):
        changed = _diff_mapping(old.get(name), new.get(name))
        if changed:
            add(cls, name, changed)
    if not _same(old.get("generator"), new.get("generator")):
        add(HARNESS, "generator",
            set((new.get("harnesses") or {}).keys())
            | set((old.get("harnesses") or {}).keys()))
    if not _same(old.get("educational"), new.get("educational")):
        add(EDUCATIONAL_METADATA, "educational")

    report.classes = [c for c in CLASSES if c in report.fields]
    if claimed and set(report.classes) - {claimed}:
        # A claim narrower than the diff is never believed. (A claim that
        # matches or is broader changes nothing either: classes come from
        # the diff alone.)
        report.claim_rejected = True
    return report


#: The matrix in the module docstring, as data.
MATRIX = {
    EDITORIAL: (PRESERVE, PRESERVE, REVIEW),
    CANONICAL: (INVALIDATE, INVALIDATE, REVIEW),
    LANGUAGE_BINDING: (PRESERVE, RETEST, PRESERVE),
    HARNESS: (PRESERVE, RETEST, PRESERVE),
    RUNTIME: (PRESERVE, RETEST, PRESERVE),
    TEST_SUITE: (INVALIDATE, RETEST, REVIEW),
    REFERENCE: (INVALIDATE, PRESERVE, REVIEW),
    EDUCATIONAL_METADATA: (PRESERVE, PRESERVE, REVIEW),
}

#: Classes whose certification action covers EVERY language.
_ALL_LANGUAGES = (CANONICAL, TEST_SUITE)


def actions(report, languages, reference_languages=()):
    """
    {"correctness": action, "certification": {language: action},
     "educational": action} for a report.

    The most severe action wins per dimension. A per-language class touches
    certification only for its languages; HARNESS and RUNTIME escalate
    correctness to RETEST when they touch a reference language.
    """
    correctness, educational = PRESERVE, PRESERVE
    certification = {language: PRESERVE for language in languages}

    def worst(a, b):
        return a if _SEVERITY[a] >= _SEVERITY[b] else b

    for cls in report.classes:
        c_act, cert_act, e_act = MATRIX[cls]
        affected = report.languages.get(cls, set())
        if cls in (HARNESS, RUNTIME) and affected & set(reference_languages):
            c_act = worst(c_act, RETEST)
        correctness = worst(correctness, c_act)
        educational = worst(educational, e_act)
        targets = languages if (cls in _ALL_LANGUAGES or not affected) \
            and cert_act != PRESERVE else affected
        for language in targets:
            if language in certification:
                certification[language] = worst(certification[language],
                                                cert_act)
    return {"correctness": correctness, "certification": certification,
            "educational": educational}
