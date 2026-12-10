"""
common.languages — the single source of truth for programming languages
(M4 Phase B).

Language identity used to be a bare string repeated in four places that
drifted apart, and that drift caused three separate production bugs:

  1. `LANGUAGE_IDS` held "js" but not "javascript", while the serializer
     accepted "javascript" — so every JavaScript submission failed with
     "Unsupported language".
  2. `hidden_wrapper_code` keys disagreed across seed generations, which is
     why `WRAPPER_LANGUAGE_ALIASES` exists at all.
  3. Found while writing this module: `ALLOWED_LANGUAGES` omitted **"c"**,
     so the serializer rejected every C submission — even though Judge0 has
     an id for it, `reseed_questions` generates C stubs, and the frontend
     offers C with a self-contained main() skeleton. A student could pick C,
     write a solution, and be told the language is unsupported.

Three symptoms of one cause is a pattern, not bad luck. Everything that
needs to know about a language now derives from `REGISTRY`, so adding one is
a single edit and the maps cannot disagree.

Deliberately plain data — no Django import, no ORM, no settings. It is
imported by the serializer, the Judge0 runner and the wrapper resolver, and
a dependency in the other direction would create an import cycle.
"""

import os

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    """One supported language and everything the platform needs about it."""

    key: str            # canonical internal name
    label: str          # display name for the UI
    judge0_id: int      # Judge0 language_id
    extension: str      # file extension, for downloads
    aliases: tuple      # other accepted spellings (must be unique globally)
    self_contained: bool = False   # True => student writes a whole program
    # Spelling the SPA uses as its selector value and boilerplate key, when
    # it differs from `key`. Only JavaScript does: the backend canonicalises
    # to "javascript" while the UI has always used "js". Recorded here so the
    # difference lives in one place instead of being rediscovered on both
    # sides — it is the mismatch that gave every JavaScript user an empty
    # editor. None means "same as key".
    ui_key: str = None

    @property
    def spellings(self):
        """Canonical key first, then aliases — the wrapper lookup order."""
        return (self.key,) + self.aliases

    @property
    def frontend_key(self):
        return self.ui_key or self.key


#: Judge0's language id for Python, overridable by environment (M2 P2.7h-12).
#:
#: 71 is Python 3.8.1, which is what this platform ran on until it was found to
#: reject PEP 585 subscripted generics — `list[list[str]]` raises
#: `TypeError: 'type' object is not subscriptable` at class-definition time, so
#: 772 of 2,926 Python starters could not execute AT ALL. The reference
#: solution of every one of them crashed before its first statement, which also
#: made a mutation quality gate report a PASS built entirely out of crashes.
#:
#: 92 is Python 3.11.2 on the SAME Judge0 deployment and the same API key: this
#: is a selection, not an upgrade, and nothing about the deployment changes.
#: 3.11 is chosen over 3.12/3.13/3.14 because it is the oldest option that
#: supports PEP 585, which minimises semantic drift from 3.8.
#:
#: Verified equivalent before switching: q3309 (the only PUBLISHED,
#: ORACLE_VERIFIED question) reproduces all 12 stored outputs identically under
#: both 71 and 92, and q1436 reproduces all 13 under 92 while crashing on all
#: 13 under 71.
#:
#: Read from the environment rather than Django settings deliberately — this
#: module is imported by the serializer, the Judge0 runner and the wrapper
#: resolver, and the module docstring's "no settings import" rule exists to
#: keep that from becoming an import cycle. The override also means a rollback
#: is an environment variable, not a deployment.
def _python_judge0_id(default=92):
    raw = os.environ.get("JUDGE0_PYTHON_LANGUAGE_ID")
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        # A typo must not silently fall back to a different interpreter than
        # the operator asked for; refuse loudly at import.
        raise ValueError(
            f"JUDGE0_PYTHON_LANGUAGE_ID must be an integer Judge0 language "
            f"id, got {raw!r}")


PYTHON_JUDGE0_ID = _python_judge0_id()


# Order is display order in the language selector.
REGISTRY = (
    Language("python", "Python", PYTHON_JUDGE0_ID, "py", ()),
    Language("java", "Java", 62, "java", ()),
    Language("cpp", "C++", 54, "cpp", ("c++",), self_contained=True),
    # self_contained: C and C++ have no generic wrapper, so the student
    # writes a complete program including main(). Python/Java/JS use runtime
    # reflection over a Solution class instead.
    Language("c", "C", 50, "c", (), self_contained=True),
    Language("javascript", "JavaScript", 63, "js", ("js",), ui_key="js"),
)


#: The runtime each (language, Judge0 id) is EXPECTED to name (D-core Phase 1).
#:
#: Observed from the provider's own metadata — `GET /languages/{id}` on the
#: RapidAPI Judge0 CE deployment, 2026-10-03, no submissions — and recorded so
#: the runtime is a stated policy rather than whatever answers. Newer runtimes
#: exist on the same deployment (Java 17 as 91, Node 18/20/22 as 93/97/102,
#: GCC 14.1 as 103/105, Python 3.12-3.14 as 100/109/113) and are deliberately
#: NOT selected: changing a runtime changes semantics, so it must be a
#: deliberate certification event, never a silent upgrade.
#:
#: An observed name that differs from this policy — or a Python id override
#: with no entry here — is reported as a policy mismatch by
#: `groups.execution_identity`, and an identity with a mismatch can never be
#: more than UNKNOWN assurance.
EXPECTED_RUNTIMES = {
    ("python", 92): "Python (3.11.2)",
    # The pre-P2.7h-12 interpreter, kept so a rollback by environment variable
    # is a known runtime rather than an unpinned one.
    ("python", 71): "Python (3.8.1)",
    ("java", 62): "Java (OpenJDK 13.0.1)",
    ("cpp", 54): "C++ (GCC 9.2.0)",
    ("c", 50): "C (GCC 9.2.0)",
    ("javascript", 63): "JavaScript (Node.js 12.14.0)",
}


def expected_runtime(name, judge0_language_id=None):
    """
    The runtime name policy expects for `name` under `judge0_language_id`
    (default: the language's configured id), or None when the pair is not
    pinned by policy.
    """
    lang = get(name)
    if lang is None:
        return None
    language_id = lang.judge0_id if judge0_language_id is None \
        else judge0_language_id
    return EXPECTED_RUNTIMES.get((lang.key, language_id))


def export_payload():
    """
    The registry as plain data, for generating the frontend's copy.

    Consumed by `manage.py export_languages`, which writes
    `studysphere-ai-11/src/lib/languages.generated.json`. Keeping the shaping
    here rather than in the command means the contract lives next to the data
    it describes.
    """
    return {
        "_comment": (
            "GENERATED from backend/LearnLM/common/languages.py by "
            "`manage.py export_languages`. Do not edit by hand — CI "
            "regenerates and fails on drift."
        ),
        "languages": [
            {
                "key": lang.frontend_key,
                "backendKey": lang.key,
                "label": lang.label,
                "extension": lang.extension,
                "spellings": list(lang.spellings),
                "selfContained": lang.self_contained,
            }
            for lang in REGISTRY
        ],
    }

_BY_SPELLING = {
    spelling: lang for lang in REGISTRY for spelling in lang.spellings
}

# Guard against a typo silently shadowing a language: two entries claiming
# the same spelling would make one unreachable, which is precisely the class
# of bug this module exists to prevent.
_expected = sum(len(lang.spellings) for lang in REGISTRY)
if len(_BY_SPELLING) != _expected:
    raise RuntimeError(
        "Duplicate language spelling in common.languages.REGISTRY — "
        "one language is shadowing another."
    )


def get(name):
    """Resolve any accepted spelling to its Language, or None."""
    if not name:
        return None
    return _BY_SPELLING.get(str(name).strip().lower())


def is_supported(name):
    return get(name) is not None


def canonical(name):
    """Canonical key for any accepted spelling, or None."""
    lang = get(name)
    return lang.key if lang else None


def judge0_id(name):
    lang = get(name)
    return lang.judge0_id if lang else None


def wrapper_spellings(name):
    """
    Keys to try when looking a language up in `Question.hidden_wrapper_code`,
    most-canonical first. Seed data is inconsistent across generations, so a
    template may be filed under any accepted spelling.
    """
    lang = get(name)
    return lang.spellings if lang else ((str(name).lower(),) if name else ())


def is_self_contained(name):
    lang = get(name)
    return bool(lang and lang.self_contained)


# ── Derived views, so existing call sites keep their shape ────────────────
# These replace the hand-maintained dicts that drifted. They are built from
# REGISTRY, so they cannot disagree with it or with each other.

ACCEPTED_SPELLINGS = frozenset(_BY_SPELLING)
CANONICAL_KEYS = tuple(lang.key for lang in REGISTRY)
LANGUAGE_IDS = {spelling: lang.judge0_id for spelling, lang in _BY_SPELLING.items()}
SELF_CONTAINED = frozenset(lang.key for lang in REGISTRY if lang.self_contained)
