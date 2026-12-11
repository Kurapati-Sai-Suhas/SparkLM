"""
Generated language bindings (D-core Phase 2). PURE: code generation only.

For each of python, javascript, java, c and cpp a binding produces:

    starter    the learner-facing code: a legal, compiling stub with the
               canonical signature in that language's idiom
    harness    the program that wraps the learner's code — `{user_code}`
               marks where it goes — reads one case in the wire format,
               calls the learner, and writes the result marker and the
               graded value
    codec      readers and writers for exactly the types the problem uses,
               shared by the harness and the round-trip driver, so the
               parity tests exercise the SAME code that grades
    driver     the round-trip program for the golden corpus: reads
               `<type index> <value>` pairs and writes each value back

and a `profiles.PROFILES` entry stating the runtime, dialect, compile and run
commands. A type or kind a language cannot carry raises `LanguageUnsupported`
— a binding is never generated around a weak mapping.

Harness behaviour shared by every language:

  * the learner's exception propagates: non-zero exit, RUNTIME_ERROR;
  * a returned value of the wrong TYPE (a Python int where a bool is
    declared, a non-ASCII string, a list of the wrong fixed length, a cyclic
    linked list) is written as `TYPE_ERROR` after the marker, which never
    decodes, so it grades as WRONG_ANSWER rather than crashing the harness;
  * every harness-internal name starts with `sparklm_` (or `_sparklm_`), so
    it cannot collide with a canonical parameter name.
"""

from groups.canonical import kinds as k
from groups.canonical import types as t


class LanguageUnsupported(ValueError):
    """`language` cannot carry this kind or type."""

    def __init__(self, language, reasons):
        self.language = language
        self.reasons = list(reasons)
        super().__init__(f"{language}: " + "; ".join(self.reasons))


def support_problems(kind, language):
    """Hard (unconditional) reasons `language` cannot carry `kind`."""
    reasons = []
    if isinstance(kind, k.IoStreamKind):
        return reasons
    if isinstance(kind, k.OperationsKind) and language == "c":
        reasons.append("C has no classes; operations problems are "
                       "unsupported in C")
    for position, ctype in kind.typed_types():
        support = ctype.support(language, position)
        if not support.supported:
            reasons.append(f"{ctype.dsl()}: {support.reason}")
    return reasons


def require_support(kind, language):
    reasons = support_problems(kind, language)
    if reasons:
        raise LanguageUnsupported(language, reasons)


def types_used(kind):
    """Every distinct type a kind's harness must read or write."""
    seen = {}
    for _position, ctype in kind.typed_types():
        for sub in t.all_types_in(ctype):
            seen.setdefault(sub.dsl(), sub)
    return list(seen.values())


def mangle(ctype):
    """A stable identifier fragment for a type."""
    if isinstance(ctype, t.FixedList):
        return f"fixed{ctype.length}_{mangle(ctype.element)}"
    if isinstance(ctype, t.LinkedList):
        return f"linked_{mangle(ctype.element)}"
    if isinstance(ctype, t.ListOf):
        return f"list_{mangle(ctype.element)}"
    if isinstance(ctype, t.Nullable):
        return f"nullable_{mangle(ctype.inner)}"
    if isinstance(ctype, t.Tree):
        return f"tree_{mangle(ctype.element)}"
    return ctype.dsl()


def ordered_dependencies(ctypes):
    """`ctypes` and their parts, children first, without duplicates."""
    out, seen = [], set()

    def visit(ctype):
        for attr in ("element", "inner"):
            child = getattr(ctype, attr, None)
            if isinstance(child, t.CType):
                visit(child)
        if ctype.dsl() not in seen:
            seen.add(ctype.dsl())
            out.append(ctype)

    for ctype in ctypes:
        visit(ctype)
    return out


def binding_for(language):
    from groups.canonical.bindings import c, cpp, java, javascript, python

    return {"python": python, "javascript": javascript, "java": java,
            "c": c, "cpp": cpp}[language]


def generate(kind, language):
    """(starter, harness) for `kind` in `language`, or LanguageUnsupported."""
    require_support(kind, language)
    module = binding_for(language)
    return module.starter(kind), module.harness(kind)


#: Every module whose code decides what a generated starter or harness IS:
#: the five bindings, their profiles, and the codec they share.
_GENERATOR_MODULES = ("groups.canonical.types", "groups.canonical.kinds",
                      "groups.canonical.bindings",
                      "groups.canonical.bindings.profiles",
                      "groups.canonical.bindings.python",
                      "groups.canonical.bindings.javascript",
                      "groups.canonical.bindings.java",
                      "groups.canonical.bindings.c",
                      "groups.canonical.bindings.cpp")


#: The five languages a binding exists for (Phase 5).
CERTIFIABLE_LANGUAGES = ("python", "javascript", "java", "c", "cpp")

#: Modules every language's starter and harness depend on. A change here
#: stales EVERY language's certification.
SHARED_GENERATOR_MODULES = ("groups.canonical.types",
                            "groups.canonical.kinds",
                            "groups.canonical.bindings",
                            "groups.canonical.bindings.profiles")


def generator_digest(language=None):
    """
    A digest of the code that GENERATES canonical starters and harnesses
    (D-core rule L3). Certification is keyed to it, so a generator change —
    an environment change that creates no question version — makes a
    certification STALE until it is re-earned (audit F9).

    Per language since Phase 5 (S1): `generator_digest("java")` covers the
    shared modules plus `bindings.java` only, so an edit to the Java binding
    stales Java and nothing else, while an edit to a shared module stales
    all five. `generator_digest()` (no language) keeps the all-modules
    digest that version manifests record.
    """
    import hashlib
    import importlib
    import inspect

    if language is None:
        names = _GENERATOR_MODULES
    else:
        if language not in CERTIFIABLE_LANGUAGES:
            raise LanguageUnsupported(language, ["no binding exists"])
        names = SHARED_GENERATOR_MODULES + (
            f"groups.canonical.bindings.{language}",)
    hasher = hashlib.sha256()
    if language is not None:
        hasher.update(b"per-language\0" + language.encode() + b"\0")
    for name in names:
        source = inspect.getsource(importlib.import_module(name))
        hasher.update(name.encode() + b"\0" + source.encode("utf-8") + b"\0")
    return hasher.hexdigest()


def roundtrip_driver(ctypes, language):
    """The golden-corpus round-trip program for `ctypes` in `language`."""
    reasons = []
    for ctype in ctypes:
        support = ctype.support(language, t.POSITION_PARAM)
        if not support.supported:
            reasons.append(f"{ctype.dsl()}: {support.reason}")
    if reasons:
        raise LanguageUnsupported(language, reasons)
    return binding_for(language).roundtrip_driver(list(ctypes))
