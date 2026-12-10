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
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from common import execution_config, languages
from groups import execution_contract, execution_identity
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

    def handle(self, *args, **options):
        config = execution_config.judge0_config()
        provider = Judge0Provider(config)
        write = self.stdout.write

        try:
            about = provider.about()
            config_info = provider.config_info()
        except ProviderMetadataError as exc:
            raise CommandError(f"provider metadata unavailable: {exc}")

        limits_sent = execution_contract.judge0_resource_limits()
        identities, problems = [], []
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
            self._record(identities, options["alias"],
                         {"provider_enable_wait_result": wait_enabled,
                          "result_mode": config.result_mode})

        if options["check"] and problems:
            raise CommandError(f"{len(problems)} runtime policy problem(s)")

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
