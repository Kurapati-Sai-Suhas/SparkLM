"""
QP-G96 Agent A: hardening of `scripts/qpg95_canary_campaign.py` before the
first live run.

  A-1  `execute` and `metadata` refuse anything but Judge0 CE on RapidAPI
       under the DEFAULT limits (5.0 s / 256000 KB): a stray JUDGE0_URL,
       JUDGE0_CPU_TIME_LIMIT or JUDGE0_MEMORY_LIMIT is refused before any
       request, never certified as "LIVE Judge0".
  A-2  a command that refuses AFTER its ledger run opened is INCOMPLETE
       (resume line printed), never "nothing written".
  A-4  `metadata`: the unbilled GR-158 check (`runtime_identity --check`),
       7 GETs, no submission, nothing recorded, both owner switches.

Everything is local: FakeJudge0 in-process, `requests` a tripwire unless a
test hands `requests.get` to the fake. Nothing here is Judge0 evidence.
"""

import json
import pathlib
import re

import pytest

from groups import test_qpg95_canary_campaign as t95
from groups.models import RuntimeIdentity, RuntimeObservation
from groups.test_qpg95_canary_campaign import (  # noqa: F401  (fixtures)
    canary, default_limits, fake, judge0_env, live, local, no_network,
    prepared,
)

A = t95.A


def campaign():
    return t95.campaign


def _metadata_args(args, phrase=True):
    return campaign().parse_args(
        ["metadata", "--db", args.db, "--port", str(args.port), "--run-dir",
         args.run_dir]
        + (["--owner-authorized-metadata", campaign().METADATA_PHRASE]
           if phrase else []))


def _identity_rows():
    return (RuntimeIdentity.objects.count(),
            RuntimeObservation.objects.count())


# ═════════════════════════════════════════════════════════════
# A-1: only Judge0 CE on RapidAPI, only the default limits
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("env,needle", [
    ({"JUDGE0_URL": "https://judge0.example.org"}, "unset JUDGE0_URL"),
    ({"JUDGE0_CPU_TIME_LIMIT": "6"}, "are not the defaults"),
    ({"JUDGE0_MEMORY_LIMIT": "128000"}, "are not the defaults"),
    ({"JUDGE0_CPU_TIME_LIMIT": "99"}, "JUDGE0_CPU_TIME_LIMIT must be"),
    # QP-G96 review F-02: a stray host and a non-poll result mode are
    # refused before any request.
    ({"JUDGE0_API_HOST": "judge0-extra.p.rapidapi.com"},
     "Judge0 configuration refused (nothing sent)"),
    ({"JUDGE0_RESULT_MODE": "wait"}, "unset JUDGE0_RESULT_MODE"),
])
@pytest.mark.django_db
def test_execute_refuses_anything_but_ce_under_default_limits(
        prepared, fake, live, monkeypatch, env, needle):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    before = t95.snapshot()
    with pytest.raises(campaign().Refused, match=re.escape(needle)):
        t95._run_stage(prepared["args"], "certify", "python")
    assert fake.calls == [] and t95.snapshot() == before


@pytest.mark.django_db
def test_execute_refuses_a_non_grading_python_id(prepared, fake, live,
                                                 monkeypatch):
    # JUDGE0_PYTHON_LANGUAGE_ID=71 is read at import; its effect is a
    # registry naming Python id 71 (3.8.1, pinned but not what grading uses).
    import dataclasses

    from common import languages

    monkeypatch.setattr(languages, "REGISTRY", tuple(
        dataclasses.replace(lang, judge0_id=71) if lang.key == "python"
        else lang for lang in languages.REGISTRY))
    before = t95.snapshot()
    with pytest.raises(campaign().Refused,
                       match="unset JUDGE0_PYTHON_LANGUAGE_ID"):
        t95._run_stage(prepared["args"], "certify", "python")
    assert fake.calls == [] and t95.snapshot() == before


@pytest.mark.django_db
def test_the_default_target_is_accepted(prepared, fake, live):
    config = campaign().live_judge0_config()
    assert config.host == "judge0-ce.p.rapidapi.com"
    assert fake.calls == []


# ═════════════════════════════════════════════════════════════
# A-2: a refusal after the ledger opened is INCOMPLETE
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_refusal_after_the_ledger_opened_is_incomplete(prepared, fake,
                                                         live, monkeypatch):
    from groups import certification

    original = certification.binding_changes
    monkeypatch.setattr(certification, "binding_changes",
                        lambda prepared, using="default":
                        ["forced late refusal (test)"])
    args = prepared["args"]
    with pytest.raises(campaign().Incomplete) as stopped:
        t95._run_stage(args, "certify", "python")
    report = json.loads(str(stopped.value))
    assert report["outcome"] == "INCOMPLETE"
    assert "refusing to record" in report["detail"]
    run = report["ledger_run"]
    assert run["terminal"] == "UNFINISHED" and run["possibly_billed"] == 36
    assert report["next"]["resume"] == campaign().script_command(
        args, "certify", "python", run["run_id"])
    assert fake.posts == 36

    # The resume records the results WITHOUT a new submission.
    monkeypatch.setattr(certification, "binding_changes", original)
    resumed = t95._run_stage(args, "certify", "python",
                             resume=run["run_id"])
    assert resumed["outcome"] == "COMPLETED", resumed["detail"]
    assert fake.posts == 36


# ═════════════════════════════════════════════════════════════
# A-4: the unbilled metadata check
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("phrase,flag", [(False, "1"), (True, None),
                                         (True, "yes")])
def test_metadata_needs_both_owner_switches(monkeypatch, phrase, flag):
    if flag is None:
        monkeypatch.delenv(campaign().LIVE_FLAG, raising=False)
    else:
        monkeypatch.setenv(campaign().LIVE_FLAG, flag)
    args = campaign().parse_args(
        ["metadata", "--db", "learnlm_g95_canary"]
        + (["--owner-authorized-metadata", campaign().METADATA_PHRASE]
           if phrase else []))
    with pytest.raises(campaign().Refused, match="live execution refused"):
        campaign().check_arguments(args)


def test_the_campaign_phrase_does_not_authorise_the_metadata_check(
        monkeypatch):
    monkeypatch.setenv(campaign().LIVE_FLAG, "1")
    args = campaign().parse_args(["metadata", "--db", "learnlm_g95_canary"])
    args.owner_authorized_campaign = campaign().AUTHORIZATION_PHRASE
    with pytest.raises(campaign().Refused, match="owner-authorized-metadata"):
        campaign().check_arguments(args)


@pytest.mark.django_db
def test_metadata_check_is_seven_gets_and_records_nothing(prepared, fake,
                                                          live, monkeypatch):
    import requests

    from groups import test_qpg91_judge0_certify as _c

    monkeypatch.setattr(requests, "get", fake.get)
    before, identities = t95.snapshot(), _identity_rows()
    result = campaign().cmd_metadata(_metadata_args(prepared["args"]), A)
    assert result["verdict"] == "GO", result
    assert fake.posts == 0 and fake.polls == 0
    assert fake.count("GET", "metadata") == 7
    assert t95.snapshot() == before and _identity_rows() == identities
    text = "\n".join(result["output"])
    assert "provider max" in text and "limits sent" in text
    payload = pathlib.Path(result["json"]).read_text(encoding="utf-8")
    assert _c.KEY not in payload and _c.KEY not in json.dumps(result)
    journal = campaign().read_journal(prepared["args"])
    assert journal[-1]["metadata_check"] == "GO"


@pytest.mark.django_db
def test_metadata_check_fails_closed_without_provider_maxima(
        prepared, fake, live, monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", fake.get)
    fake.config_info.pop("max_cpu_time_limit", None)
    fake.config_info.pop("max_memory_limit", None)
    identities = _identity_rows()
    with pytest.raises(campaign().Refused, match="NO-GO") as refused:
        campaign().cmd_metadata(_metadata_args(prepared["args"]), A)
    assert "UNVERIFIED" in str(refused.value)
    assert fake.posts == 0 and _identity_rows() == identities
    # QP-G96 review F-01: a NO-GO is reported as "Judge0 was contacted",
    # never as a guard that refused before any request.
    assert isinstance(refused.value, campaign().MetadataNoGo)
    assert "Judge0 was contacted" in campaign().refusal_result(refused.value)
    assert "nothing written" in campaign().refusal_result(
        campaign().Refused("a guard"))


@pytest.mark.django_db
def test_metadata_check_refuses_non_default_limits_before_any_request(
        prepared, fake, live, monkeypatch):
    import requests

    monkeypatch.setattr(requests, "get", fake.get)
    monkeypatch.setenv("JUDGE0_MEMORY_LIMIT", "512000")
    with pytest.raises(campaign().Refused, match="are not the defaults"):
        campaign().cmd_metadata(_metadata_args(prepared["args"]), A)
    assert fake.calls == []
