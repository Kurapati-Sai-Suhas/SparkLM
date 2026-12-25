"""
Question versions (D-core Phase 3).

A version is the hybrid model the gate chose: an immutable `QuestionVersion`
whose manifest names content-addressed `Artifact`s by role and language.

── Legacy snapshots ────────────────────────────────────────────────────────

Every existing question is still stored in legacy columns. A LEGACY_SNAPSHOT
version records those columns EXACTLY as they are — malformed suites
included — plus what they mean for execution today: the harness each
language would actually run (from `GradingService._build_executable`, the
same code that grades) and the harness-generator digest. Nothing is
inferred, canonicalised or repaired; a snapshot is a photograph, and it is
the honest parent a canonical pipeline version will descend from.

    role                      language   kind
    legacy_content            -          LEGACY_CONTENT      the statement
    legacy_cases              -          LEGACY_CASES        hidden_test_cases
    legacy_contract           -          LEGACY_CONTRACT     v1 / v2 / v3
    legacy_boilerplate        stored key LEGACY_BOILERPLATE  each starter
    legacy_wrapper            stored key LEGACY_WRAPPER      each wrapper
    harness                   language   HARNESS             what wraps code
    educational_metadata      -          EDUCATIONAL_METADATA title, topic,
                                                             difficulty prior

── Idempotence and concurrency ─────────────────────────────────────────────

`snapshot_legacy` takes a transaction-scoped advisory lock per question,
re-reads the question inside it, and creates a version only when the
manifest digest differs from the latest version's. Two concurrent snapshots
of an unchanged question create one version; a rollback of content creates a
NEW version (whose digest may equal an older one) — history is never
rewritten.

── Linking a submission ────────────────────────────────────────────────────

`version_for_graded_content` returns the latest version whose digest equals
the digest of the question AS IT IS NOW. If the question was edited after
its last snapshot, nothing matches and the submission records NULL: what ran
is not any recorded version, and saying otherwise would fabricate lineage.
"""

import hashlib
import json
from dataclasses import dataclass

from django.db import connections, transaction

from common import languages
from groups import change_impact, execution_identity
from groups.models import (
    Artifact, Question, QuestionVersion, QuestionVersionArtifact,
)

MANIFEST_SCHEMA = 1

#: Legacy questions declare no limits; the provider's defaults applied.
LEGACY_LIMITS = {"source": "PROVIDER_DEFAULT"}

#: Advisory-lock namespace for version creation (any constant; it only has
#: to differ from other lock users).
_LOCK_NAMESPACE = 47031


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Part:
    role: str
    language: str
    kind: str
    media_type: str
    content: str

    @property
    def digest(self):
        return sha256_text(self.content)


def _text_or_json(value):
    if isinstance(value, str):
        return value, "text/plain"
    return canonical_json(value), "application/json"


def legacy_parts(question):
    """(parts, harness_errors) for a question's legacy columns, as stored."""
    parts = [
        Part("legacy_content", "", Artifact.KIND_LEGACY_CONTENT, "text/plain",
             question.content or ""),
        Part("legacy_cases", "", Artifact.KIND_LEGACY_CASES,
             "application/json", canonical_json(question.hidden_test_cases)),
        Part("legacy_contract", "", Artifact.KIND_LEGACY_CONTRACT,
             "text/plain", str(question.execution_contract_version or "")),
    ]
    for role, kind, mapping in (
            ("legacy_boilerplate", Artifact.KIND_LEGACY_BOILERPLATE,
             question.boilerplate_code),
            ("legacy_wrapper", Artifact.KIND_LEGACY_WRAPPER,
             question.hidden_wrapper_code)):
        if isinstance(mapping, dict):
            for key in sorted(mapping):
                content, media = _text_or_json(mapping[key])
                parts.append(Part(role, str(key)[:20], kind, media, content))
        elif mapping not in (None, {}):
            content, media = _text_or_json(mapping)
            parts.append(Part(role, "", kind, media, content))

    harness_errors = {}
    for language in languages.CANONICAL_KEYS:
        try:
            template = execution_identity.harness_template(question, language)
        except Exception as exc:                             # noqa: BLE001
            # A question whose harness cannot be built (an unknown contract)
            # is photographed as such, not skipped silently.
            harness_errors[language] = type(exc).__name__
            continue
        parts.append(Part("harness", language, Artifact.KIND_HARNESS,
                          "text/plain", template))

    parts.append(Part(
        "educational_metadata", "", Artifact.KIND_EDUCATIONAL_METADATA,
        "application/json", canonical_json({
            "title": question.title,
            "topic_id": question.topic_id,
            "base_difficulty": question.base_difficulty,
            # Origin labels (D-core gate, Part L): the title is the author's;
            # the difficulty is a legacy prior that no learner data has ever
            # calibrated, and must never be read as empirical.
            "origin": {"title": "AUTHOR",
                       "base_difficulty": "UNCALIBRATED_PRIOR"},
        })))
    return parts, harness_errors


def build_manifest(parts, *, origin, generator_digest, limits,
                   harness_errors=None):
    return {
        "schema": MANIFEST_SCHEMA,
        "origin": origin,
        "artifacts": sorted(
            ({"role": p.role, "language": p.language, "digest": p.digest}
             for p in parts),
            key=lambda a: (a["role"], a["language"])),
        "harness_generator_digest": generator_digest,
        "limits": limits,
        "harness_errors": dict(sorted((harness_errors or {}).items())),
    }


def manifest_digest(manifest):
    return sha256_text(canonical_json(manifest))


def legacy_manifest(question):
    """(manifest, parts) for the question as it is NOW."""
    parts, errors = legacy_parts(question)
    manifest = build_manifest(
        parts, origin=QuestionVersion.ORIGIN_LEGACY_SNAPSHOT,
        generator_digest=execution_identity.harness_generator_digest(),
        limits=LEGACY_LIMITS, harness_errors=errors)
    return manifest, parts


def view(manifest, contents):
    """
    The change-impact view of a manifest. `contents` maps digest -> text for
    the artifacts the view needs to read.
    """
    by_role = {}
    for entry in manifest.get("artifacts", []):
        by_role.setdefault(entry["role"], {})[entry["language"]] = \
            entry["digest"]

    def text(role):
        digest = by_role.get(role, {}).get("")
        return None if digest is None else contents.get(digest)

    out = {
        "legacy_content": text("legacy_content"),
        "legacy_contract": text("legacy_contract"),
        "cases": text("legacy_cases"),
        "starters": dict(by_role.get("legacy_boilerplate", {})),
        "harnesses": dict(by_role.get("harness", {})),
        "generator": manifest.get("harness_generator_digest"),
        "educational": text("educational_metadata"),
    }
    # Harness-construction failures are part of what the harness IS.
    for language, error in manifest.get("harness_errors", {}).items():
        out["harnesses"][language] = f"UNBUILDABLE:{error}"
    return out


def _contents_for(manifest, parts=None, using=None):
    wanted = {entry["digest"] for entry in manifest.get("artifacts", [])}
    contents = {p.digest: p.content for p in (parts or [])}
    missing = wanted - set(contents)
    if missing:
        rows = Artifact.objects.using(using or "default").filter(
            digest__in=missing).values_list("digest", "content")
        contents.update(dict(rows))
    return contents


def latest_version(question, using=None):
    return (QuestionVersion.objects.using(using or "default")
            .filter(question_id=question.pk).order_by("-number").first())


def snapshot_legacy(question, *, label, created_by=None, using="default"):
    """
    (version, created) — the question's legacy snapshot, created only when
    its content differs from the latest version. Writes version tables only;
    the question row is read, never written.
    """
    with transaction.atomic(using=using):
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                           [_LOCK_NAMESPACE, question.pk])
        current = Question.objects.using(using).get(pk=question.pk)
        manifest, parts = legacy_manifest(current)
        digest = manifest_digest(manifest)
        latest = latest_version(current, using)
        if latest is not None and latest.digest == digest:
            return latest, False

        for part in parts:
            Artifact.objects.using(using).get_or_create(
                digest=part.digest,
                defaults={"kind": part.kind, "media_type": part.media_type,
                          "content": part.content,
                          "size_bytes": len(part.content.encode("utf-8"))})

        classes, detail = [], {}
        if latest is not None:
            report = change_impact.classify(
                view(latest.manifest, _contents_for(latest.manifest,
                                                    using=using)),
                view(manifest, _contents_for(manifest, parts)))
            classes, detail = report.classes, report.to_json()

        version = QuestionVersion.objects.using(using).create(
            question=current,
            number=1 if latest is None else latest.number + 1,
            parent=latest, digest=digest, manifest=manifest,
            origin=QuestionVersion.ORIGIN_LEGACY_SNAPSHOT,
            change_classes=classes, change_detail=detail,
            created_by_id=getattr(created_by, "pk", None),
            created_by_label=label[:64])
        QuestionVersionArtifact.objects.using(using).bulk_create([
            QuestionVersionArtifact(version=version, role=p.role,
                                    language=p.language, artifact_id=p.digest)
            for p in parts])
        return version, True


SPEC_ROLE = "problem_spec"


# ═══════════════════════════════════════════════════════════════════════
# Canonical versions (QP-G90 Phase 5, S3) — NEW canonical questions only
# ═══════════════════════════════════════════════════════════════════════

def canonical_parts(spec):
    """(parts, unsupported) — the spec plus starter/harness per language."""
    from groups.canonical import bindings

    parts = [Part(SPEC_ROLE, "", Artifact.KIND_PROBLEM_SPEC,
                  "application/json", spec.canonical_json())]
    unsupported = {}
    support = spec.language_support()
    for language in bindings.CERTIFIABLE_LANGUAGES:
        supported, reasons = support[language]
        if not supported:
            unsupported[language] = list(reasons)
            continue
        try:
            starter, harness = bindings.generate(spec.kind, language)
        except bindings.LanguageUnsupported as exc:
            unsupported[language] = exc.reasons
            continue
        parts.append(Part("starter", language, Artifact.KIND_STARTER,
                          "text/plain", starter))
        parts.append(Part("harness", language, Artifact.KIND_HARNESS,
                          "text/plain", harness))
    return parts, unsupported


def canonical_manifest(spec, parts, *, reference_language):
    from groups.canonical import bindings
    from groups.canonical.kinds import CANONICAL_WIRE_CONTRACT

    languages_present = sorted({p.language for p in parts if p.language})
    manifest = build_manifest(
        parts, origin=QuestionVersion.ORIGIN_PIPELINE,
        generator_digest=bindings.generator_digest(),
        limits=dict(spec.limits))
    manifest["generator_digests"] = {
        language: bindings.generator_digest(language)
        for language in languages_present}
    manifest["wire_contract"] = CANONICAL_WIRE_CONTRACT
    manifest["reference_language"] = reference_language
    manifest["graded_spec_digest"] = spec.graded_digest()
    return manifest


def canonical_change(parent, parent_spec, manifest, spec):
    """(classes, detail) of a canonical version against its parent."""
    if parent is None or parent.origin != QuestionVersion.ORIGIN_PIPELINE \
            or parent_spec is None:
        return [change_impact.CANONICAL], {"from": "legacy" if parent
                                           else "none"}
    classes, detail = [], {}
    if parent_spec.graded_digest() != spec.graded_digest():
        classes.append(change_impact.TEST_SUITE
                       if parent_spec.kind == spec.kind
                       and parent_spec.comparator == spec.comparator
                       else change_impact.CANONICAL)
    if parent_spec.statement != spec.statement:
        classes.append(change_impact.EDITORIAL)

    def by_language(m):
        out = {}
        for entry in m.get("artifacts", []):
            if entry["role"] in ("starter", "harness"):
                out.setdefault(entry["language"], {})[entry["role"]] = \
                    entry["digest"]
        return out

    old, new = by_language(parent.manifest), by_language(manifest)
    changed = sorted(language for language in set(old) | set(new)
                     if old.get(language) != new.get(language))
    if changed and not classes:
        classes.append(change_impact.LANGUAGE_BINDING)
        detail["languages"] = changed
    elif changed:
        detail["languages"] = changed
    return classes, detail


class RecordRefused(Exception):
    """`record_canonical` refuses: the question needs another route. The
    message is the operator's sentence; nothing was written."""


def canonical_record_refusal(question, using="default"):
    """
    None, or why no canonical version may be recorded for `question` AS
    READ. One wording for the command's preflight and for the re-check
    `record_canonical` makes under the question lock (GR-182).

    The trusted-question sentence is worded by origin: a question trusted
    through a canonical version is not "a legacy question" (QP-G95 D-03).
    """
    if question.hidden_test_cases:
        return (f"refusing: question {question.pk} has a legacy hidden "
                f"suite. Converting an EXISTING question is the S11 route "
                f"(canonicalize_question, with TypeConfirmation; runbook "
                f"section 7), not this command.")
    if question.trust_state != Question.TRUST_ORACLE_VERIFIED:
        return None
    canonical = (QuestionVersion.objects.using(using)
                 .filter(question_id=question.pk,
                         origin=QuestionVersion.ORIGIN_PIPELINE)
                 .order_by("-number").first())
    if canonical is not None:
        return (f"refusing: question {question.pk} is ORACLE_VERIFIED "
                f"through its canonical versions (latest canonical version "
                f"v{canonical.number}, id {canonical.pk}); a new version of "
                f"a trusted question is recorded only after question_demote "
                f"(then certify, review, approve, activate and promote it "
                f"again)")
    return (f"refusing: question {question.pk} is ORACLE_VERIFIED as a "
            f"legacy question; it converts only through S11 "
            f"(canonicalize_question), and a new version is recorded only "
            f"after question_demote")


def _recheck_under_the_question_lock(question_id, using):
    """
    GR-182: re-read the question AFTER waiting for any writer that holds its
    row lock, and refuse if it can no longer take a canonical version.

    The version role holds no UPDATE on groups_question, so it can take no
    row lock itself (test_qpg94_grants_locking, fact 1). The foreign key of
    the version just inserted can: its RI check takes KEY SHARE on the
    question row, which waits for the FOR UPDATE that `question_promote`
    and `question_demote` hold until they commit. Django's foreign keys are
    DEFERRABLE INITIALLY DEFERRED, so the check is made IMMEDIATE here (and
    deferred again: every deferrable constraint in this schema is initially
    deferred, so that restores the caller's state). The re-read is a new
    statement, so under READ COMMITTED it sees the promotion that commit
    released. A refusal raises inside the caller's atomic block: the
    version, its links and any snapshot made with it roll back.
    """
    with connections[using].cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    locked = Question.objects.using(using).get(pk=question_id)
    refusal = canonical_record_refusal(locked, using)
    if refusal:
        raise RecordRefused(
            f"{refusal} [re-checked under the question lock; nothing "
            f"written]")


def record_canonical(question, spec, *, label, created_by=None,
                     reference_language="python", using="default"):
    """
    (version, created): a PIPELINE version whose manifest names the spec and
    a generated starter + harness per supported language. Idempotent on the
    manifest digest. The caller has validated the spec. A question that
    needs another route (a legacy suite, or trusted: ORACLE_VERIFIED) is
    refused with `RecordRefused` — checked when the transaction starts and
    again under the question lock before it commits (GR-182).
    """
    with transaction.atomic(using=using):
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                           [_LOCK_NAMESPACE, question.pk])
        current = Question.objects.using(using).get(pk=question.pk)
        refusal = canonical_record_refusal(current, using)
        if refusal:
            raise RecordRefused(refusal)
        latest = latest_version(current, using)
        if latest is None:
            # The legacy row is photographed first: a canonical version
            # descends from what the question was (spec section 1.3).
            latest, _ = snapshot_legacy(current, label=label,
                                        created_by=created_by, using=using)
        parts, _unsupported = canonical_parts(spec)
        manifest = canonical_manifest(spec, parts,
                                      reference_language=reference_language)
        digest = manifest_digest(manifest)
        if latest.digest == digest:
            return latest, False
        for part in parts:
            Artifact.objects.using(using).get_or_create(
                digest=part.digest,
                defaults={"kind": part.kind, "media_type": part.media_type,
                          "content": part.content,
                          "size_bytes": len(part.content.encode("utf-8"))})
        parent_spec, _problem = spec_for(latest, using)
        classes, detail = canonical_change(latest, parent_spec, manifest,
                                           spec)
        version = QuestionVersion.objects.using(using).create(
            question=current, number=latest.number + 1, parent=latest,
            digest=digest, manifest=manifest,
            origin=QuestionVersion.ORIGIN_PIPELINE, change_classes=classes,
            change_detail=detail,
            created_by_id=getattr(created_by, "pk", None),
            created_by_label=label[:64])
        QuestionVersionArtifact.objects.using(using).bulk_create([
            QuestionVersionArtifact(version=version, role=p.role,
                                    language=p.language, artifact_id=p.digest)
            for p in parts])
        _recheck_under_the_question_lock(current.pk, using)
        return version, True


def version_artifact(version, role, language, using=None):
    """The content of `version`'s `role` artifact in `language`, or None."""
    return (QuestionVersionArtifact.objects.using(using or "default")
            .filter(version=version, role=role, language=language)
            .values_list("artifact__content", flat=True).first())


def spec_for(version, using=None):
    """
    (ProblemSpec or None, problem) for `version`.

    A version is CANONICAL exactly when it links a PROBLEM_SPEC artifact; a
    legacy snapshot links none and yields (None, ""). A linked spec that does
    not parse or validate yields (None, the reason): it is never believed, and
    the caller must not fall back to treating the version as legacy. The one
    definition both the census and derived trust read (audit: derive() used
    to hard-code "no spec").
    """
    link = (QuestionVersionArtifact.objects.using(using or "default")
            .filter(version=version,
                    artifact__kind=Artifact.KIND_PROBLEM_SPEC)
            .values_list("artifact__content", flat=True).first())
    if link is None:
        return None, ""
    return parse_recorded_spec(link)


def parse_recorded_spec(content):
    """(ProblemSpec, "") for a recorded spec's text, or (None, reason)."""
    from groups.canonical import spec as canonical_spec

    try:
        spec = canonical_spec.parse_spec(json.loads(content))
    except (ValueError, TypeError, canonical_spec.SpecError) as exc:
        return None, f"the recorded spec does not parse: {exc}"
    problems = spec.validate()
    if problems:
        return None, f"the recorded spec is invalid: {problems[:3]}"
    return spec, ""


def bound_version(question, using=None):
    """
    The recorded LEGACY_SNAPSHOT whose content is exactly what `question`
    holds now, or None — read-only, for the evidence writers that BIND a
    version (GR-115: quality runs, reviews, approvals). Unlike
    `version_for_graded_content` it does not swallow database errors: a
    writer that cannot read the version table must fail, not bind nothing.
    """
    manifest, _parts = legacy_manifest(question)
    return (QuestionVersion.objects.using(using or "default")
            .filter(question_id=question.pk,
                    digest=manifest_digest(manifest))
            .order_by("-number").first())


def version_for_graded_content(question, using=None):
    """
    The recorded version whose content is exactly what `question` holds now,
    or None. Never raises: a provenance defect must not fail a submission.
    """
    try:
        manifest, _parts = legacy_manifest(question)
        return (QuestionVersion.objects.using(using or "default")
                .filter(question_id=question.pk,
                        digest=manifest_digest(manifest))
                .order_by("-number").first())
    except Exception:                                        # noqa: BLE001
        return None
