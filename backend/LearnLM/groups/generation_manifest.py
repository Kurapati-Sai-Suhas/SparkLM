"""
The generation manifest: what one generated statement/starter pair claims
about itself, and the check that binds it to the question it is applied to
(QP-G87 GR-103; split out of `reseed_generation` in QP-G88).

Why a module of its own (QP-G88, review finding F-03): the two writers that
apply a generated artifact — `reseed_statement` and `declare_signature` —
now REQUIRE a manifest even when run directly, so they must be able to
validate one. `reseed_generation` can construct an LLM provider; the writers
must never import it (a test pins that). This module holds only the manifest
format and its validation, imports nothing that can reach a provider, and is
re-exported by `reseed_generation` so every existing caller keeps working.
"""

import datetime
import hashlib
import json
import pathlib
import re

from django.core.management.base import CommandError

from groups import reseed_authoring

#: 2 since QP-G87 (GR-103): the manifest names the language and contract the
#: starter was generated for, and each file's own sha256. A v1 manifest is
#: refused, not reinterpreted.
MANIFEST_SCHEMA_VERSION = 2

#: The one language this generator writes a starter in.
GENERATED_LANGUAGE = "python"

STATUS_READY = "READY_FOR_REVIEW"
STATUS_REJECTED = "REJECTED"


def artifact_digest(statement_html, starter_source):
    """Identity of the pair, so a manifest cannot drift from its files."""
    digest = hashlib.sha256()
    digest.update(b"statement\0")
    digest.update((statement_html or "").encode("utf-8"))
    digest.update(b"\0starter\0")
    digest.update((starter_source or "").encode("utf-8"))
    return digest.hexdigest()


# ═════════════════════════════════════════════════════════════
# Binding an artifact to the question it is applied to (QP-G87, GR-103)
# ═════════════════════════════════════════════════════════════

text_sha256 = reseed_authoring.text_sha256


def manifest_filename(question_id):
    return f"{question_id}.manifest.json"


def expected_outputs(question_id):
    """The only two file names a manifest may name for this question."""
    return {"statement": f"{question_id}.statement.html",
            "starter": f"{question_id}.starter.py"}


_HEX64 = re.compile(r"^[0-9a-f]{64}$")

#: Every key the writer relies on, and the type it must have. A manifest that
#: lacks one is refused — partial provenance is not provenance.
_REQUIRED = {
    "manifest_schema_version": int, "question_id": int, "batch_key": str,
    "frozen_batch": bool, "applicable": bool, "status": str,
    "input_digest": str, "artifact_digest": str, "statement_sha256": str,
    "starter_sha256": str, "language": str, "execution_contract_version": str,
    "generator_version": str, "prompt_template_version": str,
    "provider": str, "provider_version": str, "generated_at": str,
    "outputs": dict,
}


def load_manifest(content_dir, question_id):
    """(manifest, problems). Never raises for a missing or broken file."""
    location = content_dir / manifest_filename(question_id)
    if not location.is_file():
        return None, [f"no generation manifest {location.name}: an artifact "
                      f"with no manifest has no provenance and is not applied"]
    try:
        manifest = json.loads(location.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [f"{location.name} is not valid JSON: {exc}"]
    if not isinstance(manifest, dict):
        return None, [f"{location.name} does not hold an object"]
    return manifest, []


def application_problems(manifest, *, question, batch, record, content_dir,
                         now=None):
    """
    (problems, texts) for applying `manifest`'s artifact to `question` in
    `batch` — problems == [] means it may be applied, and `texts` holds the
    verified statement and starter, keyed "statement" and "starter".

    Fails CLOSED on: no manifest, a malformed or partial one, an old schema,
    another question, another batch, an unfrozen or inapplicable artifact, a
    pre-image other than the one this batch froze, another language or
    contract, unidentified generation, files the manifest does not name, and
    any byte of either file that differs from what was generated.

    The texts are returned so the caller can pass their digests on to the
    writers, which re-verify the text they actually write (TOCTOU).
    """
    if manifest is None:
        return ["no generation manifest"], {}

    problems = []
    for key, kind in _REQUIRED.items():
        value = manifest.get(key)
        if not isinstance(value, kind) or (kind is int
                                          and isinstance(value, bool)):
            problems.append(f"manifest field {key!r} is missing or not a "
                            f"{kind.__name__}")
    if problems:
        return problems, {}

    if manifest["manifest_schema_version"] != MANIFEST_SCHEMA_VERSION:
        problems.append(
            f"manifest schema v{manifest['manifest_schema_version']} is not "
            f"v{MANIFEST_SCHEMA_VERSION}; regenerate the artifact")
    if manifest["question_id"] != question.pk:
        problems.append(f"the manifest is for question "
                        f"{manifest['question_id']}, not {question.pk}")
    if manifest["batch_key"] != batch.batch_key:
        problems.append(f"the manifest was generated for batch "
                        f"{manifest['batch_key']!r}, not {batch.batch_key!r}")
    if not (manifest["frozen_batch"] and manifest["applicable"]):
        problems.append("the manifest marks the artifact as not applicable "
                        "(generated outside a frozen batch)")
    if manifest["status"] != STATUS_READY:
        problems.append(f"the manifest status is {manifest['status']}, not "
                        f"{STATUS_READY}")
    if record is None or manifest["input_digest"] != record.state_digest:
        problems.append(
            "the artifact was generated against a question state that is not "
            "the pre-image this batch froze (outdated or foreign pre-image)")
    if manifest["language"] != GENERATED_LANGUAGE:
        problems.append(f"the starter is {manifest['language']!r}; signature "
                        f"declaration writes {GENERATED_LANGUAGE!r} only")
    live_contract = (question.execution_contract_version or "").strip() or "v1"
    frozen_contract = ((record.execution_contract_version or "").strip()
                       or "v1") if record is not None else None
    generated_contract = manifest["execution_contract_version"]
    if generated_contract != live_contract \
            or generated_contract != frozen_contract:
        problems.append(
            f"the artifact was generated under contract "
            f"{manifest['execution_contract_version']!r}; the question "
            f"declares {live_contract!r} and the batch froze "
            f"{frozen_contract!r}")
    for key in ("generator_version", "prompt_template_version", "provider",
                "provider_version"):
        if not manifest[key].strip():
            problems.append(f"the manifest does not identify its {key}")
    for key in ("input_digest", "artifact_digest", "statement_sha256",
                "starter_sha256"):
        if not _HEX64.match(manifest[key]):
            problems.append(f"manifest field {key!r} is not a sha256")

    try:
        generated_at = datetime.datetime.fromisoformat(manifest["generated_at"])
    except ValueError:
        generated_at = None
    if generated_at is None or generated_at.tzinfo is None:
        problems.append("the manifest's generated_at is not a timezone-aware "
                        "ISO timestamp")
    else:
        now = now or datetime.datetime.now(datetime.timezone.utc)
        if batch.frozen_at is None or generated_at < batch.frozen_at:
            problems.append("the artifact was generated before the batch "
                            "froze its pre-images")
        if generated_at > now + datetime.timedelta(minutes=5):
            problems.append("the manifest claims to have been generated in "
                            "the future")

    if manifest["outputs"] != expected_outputs(question.pk):
        problems.append(f"the manifest names files "
                        f"{manifest['outputs']!r}; only "
                        f"{expected_outputs(question.pk)!r} may be applied")
    if problems:
        return problems, {}

    texts = {}
    for role, name in expected_outputs(question.pk).items():
        location = content_dir / name
        if not location.is_file():
            problems.append(f"{name} is named by the manifest but not on disk")
            continue
        try:
            texts[role] = location.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            problems.append(f"{name} is not valid UTF-8 ({exc.reason})")
    if problems:
        return problems, {}

    if text_sha256(texts["statement"]) != manifest["statement_sha256"]:
        problems.append("the statement file is not the one that was "
                        "generated (sha256 differs from the manifest)")
    if text_sha256(texts["starter"]) != manifest["starter_sha256"]:
        problems.append("the starter file is not the one that was generated "
                        "(sha256 differs from the manifest)")
    if artifact_digest(texts["statement"], texts["starter"]) \
            != manifest["artifact_digest"]:
        problems.append("the two files do not digest to the manifest's "
                        "artifact digest; the pair is stale or mixed")
    return problems, (texts if not problems else {})


def load_manifest_path(path):
    """(manifest, problems) for a manifest named by PATH (the writers' form)."""
    location = pathlib.Path(path)
    if not location.is_file():
        return None, [f"no generation manifest at {path}: an artifact with no "
                      f"manifest has no provenance and is not applied"]
    try:
        manifest = json.loads(location.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [f"{location.name} is not valid JSON: {exc}"]
    if not isinstance(manifest, dict):
        return None, [f"{location.name} does not hold an object"]
    return manifest, []


class ArtifactNotBound(CommandError):
    """A writer was handed content no valid manifest binds to the question."""


def require_bound_text(manifest_path, *, question, batch, record, role, text,
                       source):
    """
    The manifest, after proving `text` is exactly what it generated for THIS
    question, batch and frozen pre-image — or a refusal (QP-G88, review
    finding F-03).

    Before QP-G88 the manifest was checked only when the ORCHESTRATOR ran:
    `reseed_statement` and `declare_signature`, run directly, applied any file
    and left an audit trail identical to an orchestrated one. Both writers now
    require `--manifest` and call this. `role` is "statement" or "starter";
    `text` is the content the writer holds in memory — the bytes it will
    write — so a file swapped after validation is refused here (TOCTOU).

    What it cannot do: a manifest is an unsigned file, so a person able to run
    the writer role could still write a consistent one by hand. That residual
    is a privilege boundary, recorded in GR-103.
    """
    manifest, problems = load_manifest_path(manifest_path)
    if not problems:
        problems, _texts = application_problems(
            manifest, question=question, batch=batch, record=record,
            content_dir=pathlib.Path(manifest_path).parent)
    if problems:
        raise ArtifactNotBound(
            f"the {role} is not bound to a generation manifest for question "
            f"{question.pk} in batch {batch.batch_key}:\n  - "
            + "\n  - ".join(problems))
    expected = manifest[f"{role}_sha256"]
    if text_sha256(text) != expected:
        raise ArtifactNotBound(
            f"{source} is not the {role} that was validated: its sha256 is "
            f"{text_sha256(text)}, not {expected}. Refusing: the file is not "
            f"the one the manifest generated, or it changed after it was "
            f"checked.")
    return manifest
