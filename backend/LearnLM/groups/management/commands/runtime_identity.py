"""
Observe and record the execution provider's runtime identity
(D-core Phase 1).

    python manage.py runtime_identity                     # observe, print
    python manage.py runtime_identity --json out.json     # ... and save
    python manage.py runtime_identity --record --alias X  # ... and store

METADATA ONLY. It reads `/about`, `/config_info` and `/languages/{id}` for
each of the five languages and NEVER submits code: a submission spends quota
and executes something, and an identity probe must do neither.

Without `--record` it writes nothing anywhere. With it, it stores one
`RuntimeIdentity` per language (content-addressed, so an unchanged
environment re-uses its row) and one `RuntimeObservation` per sighting — the
observations are what keep an identity MONITORED (see
`groups.execution_identity`).

`--check` exits non-zero when any language's runtime differs from
`common.languages.EXPECTED_RUNTIMES`, or when the provider's wait-mode flag
disagrees with the configured result mode: the two conditions a scheduled
probe exists to catch.

QP-G94 (GR-145). The identity carries the ONE effective limits policy
(`common.execution_config.judge0_limits()`, the limits grading and
certification both send), so a routine probe records the SAME identity a
certification is bound to. A misconfigured limit refuses before any
request. And `--record` never SILENTLY moves the configured runtime away
from a certified one: when a language's observed identity differs from the
configured identity that holds a PASS certification, nothing is recorded
unless the operator passes `--accept-identity-change` (a deliberate
certification event: eligibility on the old identity is withdrawn).
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from common import execution_config, languages
from groups import execution_identity
from groups.execution_provider import Judge0Provider, ProviderMetadataError


class Command(BaseCommand):
    help = ("Read the execution provider's metadata (no submissions) and "
            "print, save or record the runtime identity of each language.")

    def add_arguments(self, parser):
        parser.add_argument("--record", action="store_true",
                            help="Store identities and observations.")
        parser.add_argument("--alias", default="default",
                            help="Database alias to record into.")
        parser.add_argument("--json", metavar="PATH",
                            help="Also write the observed identities here.")
        parser.add_argument("--check", action="store_true",
                            help="Exit non-zero on a policy mismatch.")
        parser.add_argument(
            "--accept-identity-change", action="store_true",
            dest="accept_identity_change",
            help="With --record: record even when an observed identity "
                 "differs from a CERTIFIED configured identity (withdraws "
                 "eligibility on it until re-certification).")

    def handle(self, *args, **options):
        try:
            config = execution_config.judge0_config()
            # GR-145: validated BEFORE any request; never a silent default.
            limits_sent = execution_config.judge0_limits()
        except execution_config.ExecutionConfigError as exc:
            raise CommandError(f"refusing before any request: {exc}") \
                from exc
        provider = Judge0Provider(config)
        write = self.stdout.write

        try:
            about = provider.about()
            config_info = provider.config_info()
        except ProviderMetadataError as exc:
            raise CommandError(f"provider metadata unavailable: {exc}")

        identities, problems = [], []
        for name, value in limits_sent.items():
            maximum = config_info.get("max_" + name)
            if not isinstance(maximum, (int, float)) or \
                    isinstance(maximum, bool):
                # QP-G95 D-02: no maximum reported means UNVERIFIED, never
                # a pass (the certification runner refuses the same case).
                problems.append(
                    f"the provider does not report a numeric max_{name} "
                    f"({maximum!r}); whether it accepts {name}={value} is "
                    f"UNVERIFIED (GR-158)")
            elif value > maximum:
                problems.append(f"{name}={value} exceeds the provider's "
                                f"max_{name}={maximum}: every submission "
                                f"would be rejected")
        for lang in languages.REGISTRY:
            try:
                meta = provider.language(lang.judge0_id)
            except ProviderMetadataError as exc:
                problems.append(f"{lang.key}: metadata unavailable ({exc})")
                continue
            spec = execution_identity.build_identity(
                config, lang.key, lang.judge0_id, about=about,
                config_info=config_info, language_meta=meta,
                limits_sent=limits_sent)
            identities.append(spec)
            if not spec.policy_match:
                problems.append(
                    f"{lang.key}: provider runs {spec.runtime_name!r} for id "
                    f"{lang.judge0_id}; policy expects "
                    f"{spec.expected_runtime or '(nothing pinned)'!r}")

        wait_enabled = config_info.get("enable_wait_result")
        if (config.result_mode == execution_config.RESULT_MODE_WAIT
                and wait_enabled is False):
            problems.append(
                "the provider reports enable_wait_result=false while the "
                "configured result mode is WAIT; whether it honours "
                "wait=true is unverified without a submission")

        write(self.style.MIGRATE_HEADING("RUNTIME IDENTITY (metadata only)"))
        write(f"  provider        {config.provider}")
        write(f"  host            {execution_identity._host_of(config)}")
        write(f"  version         {about.get('version')!r}")
        write(f"  result mode     {config.result_mode} "
              f"(provider enable_wait_result={wait_enabled!r})")
        write(f"  limits sent     {limits_sent}")
        write(f"  provider max    "
              f"cpu={config_info.get('max_cpu_time_limit')!r} "
              f"memory={config_info.get('max_memory_limit')!r}")
        for spec in identities:
            write(f"  {spec.language_key:<11} id={spec.language_id:<4} "
                  f"{spec.runtime_name:<32} {spec.assurance:<10} "
                  f"{spec.digest()[:16]}")
        for problem in problems:
            write(self.style.WARNING(f"  ! {problem}"))

        if options["json"]:
            payload = {
                "provider": config.provider,
                "host": execution_identity._host_of(config),
                "provider_version": about.get("version"),
                "result_mode": config.result_mode,
                "provider_enable_wait_result": wait_enabled,
                "identities": [
                    {**spec.environment(), "assurance": spec.assurance,
                     "policy_match": spec.policy_match,
                     "identity_digest": spec.digest()}
                    for spec in identities],
                "problems": problems,
            }
            with open(options["json"], "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
            write(f"  wrote           {options['json']}")

        if options["record"]:
            limit_problems = [p for p in problems if "exceeds" in p]
            if limit_problems:
                raise CommandError("refusing to record: "
                                   + "; ".join(limit_problems))
            changes = self._certified_changes(identities, options["alias"])
            for change in changes:
                write(self.style.WARNING(f"  ! {change}"))
            if changes and not options["accept_identity_change"]:
                raise CommandError(
                    f"refusing to record (nothing written): "
                    f"{len(changes)} language(s) would move the configured "
                    f"runtime away from a CERTIFIED identity, withdrawing "
                    f"eligibility until re-certification. Restore the "
                    f"previous configuration (e.g. JUDGE0_CPU_TIME_LIMIT / "
                    f"JUDGE0_MEMORY_LIMIT), or pass --accept-identity-change "
                    f"to record it deliberately (GR-145).")
            self._record(identities, options["alias"],
                         {"provider_enable_wait_result": wait_enabled,
                          "result_mode": config.result_mode})

        if options["check"] and problems:
            raise CommandError(f"{len(problems)} runtime policy problem(s)")

    @staticmethod
    def _certified_changes(identities, alias):
        """One line per language whose observed identity differs from the
        CONFIGURED identity on which a PASS certification is recorded."""
        from groups import judge0_certification as j0
        from groups.models import LanguageCertification

        changes = []
        for spec in identities:
            observation = execution_identity.latest_observation(
                spec.language_key, alias)
            current = None if observation is None else observation.identity
            if current is None or current.identity_digest == spec.digest():
                continue
            if not LanguageCertification.objects.using(alias).filter(
                    runtime_identity=current,
                    verdict=LanguageCertification.VERDICT_PASS).exists():
                continue
            changes.append(
                f"{spec.language_key}: the observed identity "
                f"{spec.digest()[:16]} differs from the certified configured "
                f"identity {current.pk} ({current.identity_digest[:16]}) in "
                f"{j0.identity_differences(spec, current)}")
        return changes

    def _record(self, identities, alias, detail):
        from groups.models import RuntimeIdentity, RuntimeObservation

        with transaction.atomic(using=alias):
            for spec in identities:
                identity, created = (
                    RuntimeIdentity.objects.using(alias).get_or_create(
                        identity_digest=spec.digest(),
                        defaults={
                            "schema_version":
                                execution_identity.IDENTITY_SCHEMA_VERSION,
                            "provider": spec.provider,
                            "provider_host": spec.provider_host,
                            "provider_version": spec.provider_version,
                            "language_key": spec.language_key,
                            "language_id": spec.language_id,
                            "runtime_name": spec.runtime_name,
                            "expected_runtime": spec.expected_runtime,
                            "policy_match": spec.policy_match,
                            "compile_cmd": spec.compile_cmd,
                            "run_cmd": spec.run_cmd,
                            "compiler_options": spec.compiler_options,
                            "limits": spec.limits,
                            "config_digest": spec.config_digest,
                            "image_digest": spec.image_digest,
                            "assurance": spec.assurance,
                        }))
                RuntimeObservation.objects.using(alias).create(
                    identity=identity,
                    source=RuntimeObservation.SOURCE_METADATA_PROBE,
                    detail=detail)
                self.stdout.write(
                    f"  recorded        {spec.language_key} "
                    f"{'new identity' if created else 'existing identity'} "
                    f"#{identity.pk}")
