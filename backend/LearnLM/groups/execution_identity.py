"""
Exactly what executed this code? (D-core Phase 1)

An execution is attributable to an IDENTITY — the provider, its version, the
language id, the runtime that id names, the compile and run commands, the
compiler options sent, the limits in force and a digest of the provider's
configuration — and to the HARNESS that wrapped the program. This module
computes both, and the ASSURANCE with which the identity is known.

── Assurance ───────────────────────────────────────────────────────────────

    PINNED     SparkLM controls a digest-pinned image: the identity can be
               re-created and any evidence re-run on demand. Requires a
               self-hosted provider AND an image digest.
    MONITORED  provider-hosted; the identity was read from the provider's own
               metadata (version, configuration, commands), matches the
               runtime policy in `common.languages.EXPECTED_RUNTIMES`, and was
               observed within MONITOR_WINDOW. Between observations it is
               assumed, not seen.
    UNKNOWN    anything less: never observed, observed too long ago, or the
               runtime does not match policy.

The RapidAPI deployment can never be PINNED: its image is not observable
(`/isolate`, `/system_info` and `/workers` answer 404), the provider retires
runtimes on its own schedule, and which backend served a request is invisible.
`RuntimeIdentity` enforces that with a CHECK constraint; this module never
computes it.

PURE apart from `current_identity`, which reads the latest observation.
"""

import hashlib
import inspect
import json
from dataclasses import asdict, dataclass, field
from datetime import timedelta

from common import execution_config, languages

ASSURANCE_PINNED = "PINNED"
ASSURANCE_MONITORED = "MONITORED"
ASSURANCE_UNKNOWN = "UNKNOWN"
ASSURANCES = (ASSURANCE_PINNED, ASSURANCE_MONITORED, ASSURANCE_UNKNOWN)

#: How long an observation keeps an identity MONITORED.
MONITOR_WINDOW = timedelta(hours=24)

#: Bump when the identity fields change meaning.
IDENTITY_SCHEMA_VERSION = 1

#: Bump when what a submission records changes meaning. NULL on a submission
#: means "graded before provenance existed" — never a guess.
SUBMISSION_PROVENANCE_VERSION = 1

#: Limits that decide whether a program is attributable to TIME_LIMIT or
#: MEMORY_LIMIT. Judge0 names; the provider's defaults are read from
#: `/config_info` when nothing is sent.
LIMIT_FIELDS = ("cpu_time_limit", "wall_time_limit", "memory_limit",
                "stack_limit")

LIMIT_EXPLICIT = "EXPLICIT"
LIMIT_PROVIDER_DEFAULT = "PROVIDER_DEFAULT"
LIMIT_UNKNOWN = "UNKNOWN"


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, default=str)


def sha256_text(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def digest_of(value):
    return sha256_text(canonical_json(value))


# ═══════════════════════════════════════════════════════════════════════
# Runtime identity
# ═══════════════════════════════════════════════════════════════════════

def effective_limits(sent, config_info=None):
    """
    {limit: {"value": v, "source": EXPLICIT|PROVIDER_DEFAULT|UNKNOWN}}.

    What the program actually ran under: a value SparkLM sent, else the
    provider's configured default, else unknown. Recording the default is the
    point — a provider that lowers its default changes which programs time
    out, and nothing on SparkLM's side changed.
    """
    sent = sent or {}
    config_info = config_info or {}
    out = {}
    for name in LIMIT_FIELDS:
        if name in sent:
            out[name] = {"value": sent[name], "source": LIMIT_EXPLICIT}
        elif name in config_info:
            out[name] = {"value": config_info[name],
                         "source": LIMIT_PROVIDER_DEFAULT}
        else:
            out[name] = {"value": None, "source": LIMIT_UNKNOWN}
    return out


@dataclass(frozen=True)
class IdentitySpec:
    """One runtime identity, as computed — `RuntimeIdentity` stores it."""

    provider: str
    provider_host: str
    provider_version: str
    language_key: str
    language_id: int
    runtime_name: str
    expected_runtime: str
    compile_cmd: str
    run_cmd: str
    compiler_options: str
    limits: dict = field(default_factory=dict)
    config_digest: str = ""
    image_digest: str = ""
    observed: bool = False

    @property
    def policy_match(self):
        return bool(self.runtime_name) and \
            self.runtime_name == self.expected_runtime

    @property
    def assurance(self):
        return assess_assurance(self.provider, self.image_digest,
                                observed=self.observed,
                                policy_match=self.policy_match)

    def environment(self):
        """The fields that DEFINE the environment (no derived state)."""
        payload = asdict(self)
        payload.pop("observed")
        payload["schema_version"] = IDENTITY_SCHEMA_VERSION
        return payload

    def digest(self):
        return digest_of(self.environment())


def assess_assurance(provider, image_digest, *, observed, policy_match):
    if not observed or not policy_match:
        return ASSURANCE_UNKNOWN
    if provider == execution_config.PROVIDER_JUDGE0_SELF_HOSTED and \
            image_digest:
        return ASSURANCE_PINNED
    return ASSURANCE_MONITORED


def _host_of(config):
    from urllib.parse import urlparse

    return urlparse(config.base_url).hostname or config.host


def build_identity(config, language_key, language_id, *, about, config_info,
                   language_meta, limits_sent=None, compiler_options="",
                   image_digest=""):
    """The identity read from the provider's metadata — `observed=True`."""
    return IdentitySpec(
        provider=config.provider,
        provider_host=_host_of(config),
        provider_version=str((about or {}).get("version") or ""),
        language_key=language_key,
        language_id=int(language_id),
        runtime_name=str((language_meta or {}).get("name") or ""),
        expected_runtime=languages.expected_runtime(language_key, language_id)
        or "",
        compile_cmd=str((language_meta or {}).get("compile_cmd") or ""),
        run_cmd=str((language_meta or {}).get("run_cmd") or ""),
        compiler_options=compiler_options or "",
        limits=effective_limits(limits_sent, config_info),
        config_digest=digest_of(config_info) if config_info else "",
        image_digest=image_digest or "",
        observed=True,
    )


# ═══════════════════════════════════════════════════════════════════════
# Harness
# ═══════════════════════════════════════════════════════════════════════

#: Stands in for the learner's code so the harness can be digested without
#: it. Chosen to be impossible in real source.
_USER_CODE_SENTINEL = "\u0000SPARKLM-USER-CODE\u0000"


def harness_template(question, language):
    """
    The exact program that wraps a learner's code for this question and
    language, with the learner's code replaced by `{user_code}`.

    Derived from `GradingService._build_executable` itself — the function
    that builds what runs — so it cannot describe a harness other than the one
    executed. Self-contained languages (C, C++) have no harness: the template
    is just `{user_code}`.
    """
    from groups.services import GradingService

    executable, _stored = GradingService._build_executable(
        question, language, _USER_CODE_SENTINEL)
    return executable.replace(_USER_CODE_SENTINEL, "{user_code}")


def harness_digest(question, language):
    return sha256_text(harness_template(question, language))


def harness_generator_digest():
    """
    A digest of the code that GENERATES harnesses: the generic templates and
    the functions that choose and render them. Any change — a template edit, a
    new contract branch — changes it, which is what makes a generator upgrade
    visible to provenance (and, in later phases, to certification).

    It also covers the code that COMPARES output and reduces cases to a
    verdict (`GradingService.grade`, `normalize_output`, the status machine):
    a submission must say which comparator graded it, and before the audit
    nothing did (observability gap: a normalisation change would have been
    invisible in every past row).
    """
    from groups import execution_contract, execution_status, services
    from groups import utils as grading_utils

    parts = [
        services.GENERIC_PYTHON_WRAPPER,
        services.GENERIC_JAVA_WRAPPER,
        services.GENERIC_JS_WRAPPER,
        canonical_json(sorted(execution_contract.V2_WRAPPERS.items())),
        inspect.getsource(services.GradingService._build_executable),
        # QP-G95 (GR-160): the learner gate is part of what grading runs.
        inspect.getsource(services.GradingService.build_learner_executable),
        inspect.getsource(services.learner_wrapper_refusal),
        inspect.getsource(services.GradingService.prepare_stdin),
        inspect.getsource(execution_contract.render_v2),
        inspect.getsource(services.GradingService.grade),
        # Since U2a `grade` only opens the shared deadline; the comparison
        # and the reduction live here (QP-G89: was invisible to the digest).
        inspect.getsource(services.GradingService._grade_within),
        inspect.getsource(grading_utils.normalize_output),
        inspect.getsource(execution_status),
    ]
    return sha256_text("\n\u0000\n".join(parts))


# ═══════════════════════════════════════════════════════════════════════
# What a submission records
# ═══════════════════════════════════════════════════════════════════════

#: The question fields that decide how a submission is graded. Status, trust
#: and metadata are deliberately excluded: they do not change what runs.
GRADED_CONTENT_FIELDS = ("content", "hidden_test_cases", "boilerplate_code",
                         "hidden_wrapper_code", "execution_contract_version")


def question_content_digest(question):
    return digest_of({name: getattr(question, name, None)
                      for name in GRADED_CONTENT_FIELDS})


def case_record(index, outcome, verdict):
    """
    One case's provenance. The output is HASHED, never stored: it may echo a
    hidden input back (P2.5), and the hash is enough to tell whether a re-run
    reproduced it.
    """
    stdout = verdict.get("stdout") or ""
    return {
        "case": index,
        "outcome": outcome,
        "status_id": verdict.get("status_id"),
        "time": verdict.get("time"),
        "memory": verdict.get("memory"),
        "stdout_sha256": sha256_text(stdout),
        "stdout_bytes": len(stdout.encode("utf-8")),
        "token": verdict.get("token"),
    }


def latest_observation(language, using=None):
    """
    The latest `RuntimeObservation` of the runtime that GRADES `language`
    now: the configured provider, its host and the language's own id. The one
    definition every reader uses — derived trust read "the latest observation
    for this language" from ANY provider before the audit (F7), so a stale
    observation of a different deployment could vouch for this one.
    """
    from groups.models import RuntimeObservation

    config = execution_config.judge0_config()
    lang = languages.get(language)
    if lang is None:
        return None
    manager = (RuntimeObservation.objects.using(using) if using
               else RuntimeObservation.objects)
    return (manager.select_related("identity")
            .filter(identity__provider=config.provider,
                    identity__provider_host=_host_of(config),
                    identity__language_id=lang.judge0_id)
            .order_by("-observed_at").first())


def current_identity(language, now=None, using=None):
    """
    (RuntimeIdentity or None, assurance) for grading `language` now.

    The latest observed identity for the configured provider and the
    language's id. MONITORED only while the observation is fresh; otherwise
    — or when nothing was ever observed — UNKNOWN. Never raises: provenance
    must not be the reason a submission fails.
    """
    from django.utils import timezone

    try:
        observation = latest_observation(language, using)
    except Exception:                                        # noqa: BLE001
        return None, ASSURANCE_UNKNOWN
    if observation is None:
        return None, ASSURANCE_UNKNOWN
    identity = observation.identity
    now = now or timezone.now()
    if now - observation.observed_at > MONITOR_WINDOW:
        return identity, ASSURANCE_UNKNOWN
    return identity, identity.assurance


def submission_provenance(question, language, grade, limits_sent=None):
    """
    Everything `CodeSubmission` records about how it was graded, except the
    question version (Phase 3). Never raises: a provenance defect leaves the
    field empty rather than failing the learner's submission.

    Every computation is guarded (GR-126, QP-G90): the identity read and the
    limits used to run OUTSIDE any try, so a failure there was an HTTP 500
    after the provider had already been paid. A failed identity read records
    no identity (UNKNOWN assurance — never a fabricated one); failed limits
    record none. Each failure logs one line naming the field and the
    exception TYPE only: its text may carry a DSN, a host or a query.
    """
    try:
        identity, assurance = current_identity(language)
    except Exception as exc:                                 # noqa: BLE001
        _provenance_failed("runtime_identity", exc)
        identity, assurance = None, ASSURANCE_UNKNOWN
    try:
        limits = effective_limits(
            limits_sent, None if identity is None else
            {name: entry.get("value") for name, entry in
             (identity.limits or {}).items()
             if entry.get("source") == LIMIT_PROVIDER_DEFAULT})
    except Exception as exc:                                 # noqa: BLE001
        _provenance_failed("limits", exc)
        limits = None
    record = {
        "provenance_version": SUBMISSION_PROVENANCE_VERSION,
        "runtime_identity": identity,
        "execution_assurance": assurance,
        "execution_attributable": True,
        "limits": limits,
        "case_results": list(getattr(grade, "case_records", None) or []),
        "question_content_digest": None,
        "harness_digest": None,
        "harness_generator_digest": None,
        # Phase 3: the recorded version that IS what was graded, else None.
        "question_version": None,
    }
    try:
        from groups import question_versions

        record["question_version"] = \
            question_versions.version_for_graded_content(question)
    except Exception as exc:                                 # noqa: BLE001
        _provenance_failed("question_version", exc)
        record["question_version"] = None
    for key, compute in (
            ("question_content_digest",
             lambda: question_content_digest(question)),
            ("harness_digest", lambda: harness_digest(question, language)),
            ("harness_generator_digest", harness_generator_digest)):
        try:
            record[key] = compute()
        except Exception as exc:                             # noqa: BLE001
            _provenance_failed(key, exc)
            record[key] = None
    return record


def _provenance_failed(field_name, exc):
    """
    One safe operator line for a provenance field left empty (GR-126).

    The exception TYPE only, never `str(exc)`: a failed database read can
    carry a connection string, and this line goes to the application log.
    `CodeSubmission` has no column for a provenance error (the record is
    splatted into the model), so the empty field plus this line is the
    signal; a counter would need a model change.
    """
    import logging

    logging.getLogger(__name__).warning(
        "submission provenance: %s left empty (%s)", field_name,
        type(exc).__name__)
