"""
QP-G95 Agent F: `scripts/qpg95_canary_campaign.py`, the owner's NON-PRODUCTION
Judge0 canary campaign tool.

Everything here is local: the campaign runs against this test database,
through `default` as the campaign alias (A). In production use the campaign
alias is `canary` (common/operator_aliases.py, CANARY_*) and must resolve to
the SAME database as `default`: those mapping checks are tested with a
`canary` entry that differs, and refuse before any connection is used.
Django cannot give pytest a second alias inside the test transaction (a
shared wrapper keeps alias `default` and trips cross-database subquery
checks), so the in-process runs use A = "default". Judge0 is the
in-process `FakeJudge0` (`judge0_certification._http` patched; `requests` is
a tripwire). No test opens a real network socket. Nothing here is Judge0
evidence.

The script's pre-Django bootstrap (fresh database, `.env` blocked, the
`canary` alias built from CANARY_*) is exercised end to end only by the
opt-in subprocess test at the bottom (QPG95_CANARY_E2E_DB).
"""

import importlib.util
import json
import os
import pathlib
import re
import socket
import subprocess
import sys

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections

from groups import judge0_ledger as jl
from groups.models import (
    LanguageCertification, OracleExecution, QualityRun, Question,
    QuestionVersion, ReferenceSolution,
)
from groups import test_qpg91_judge0_certify as _c
from groups.test_qpg90_canonical_lifecycle import toolchain_blocker
from groups.test_qpg91_judge0_fake import CE_HOST, Resp

judge0_env = _c.judge0_env
local = _c.local
fake = _c.fake
no_network = _c.no_network            # autouse: `requests` is a tripwire

SCRIPT = pathlib.Path(settings.BASE_DIR) / "scripts" / \
    "qpg95_canary_campaign.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("qpg95_canary_campaign",
                                                  SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


campaign = _load_script()
REAL_PATTERN = campaign.NAME_PATTERN
FIVE = campaign.LANGUAGES
A = "default"                          # the in-process campaign alias


@pytest.fixture(autouse=True)
def default_limits(monkeypatch):
    for name in ("JUDGE0_CPU_TIME_LIMIT", "JUDGE0_MEMORY_LIMIT"):
        monkeypatch.delenv(name, raising=False)


def snapshot():
    from groups.models import CodingPortal, Topic
    return {model.__name__: model.objects.count() for model in (
        Question, QuestionVersion, ReferenceSolution, LanguageCertification,
        OracleExecution, QualityRun, jl.Judge0LedgerRun,
        jl.Judge0LedgerEvent, get_user_model(), CodingPortal, Topic)}


# ═════════════════════════════════════════════════════════════
# The campaign database for in-process tests
# ═════════════════════════════════════════════════════════════

def _set_marker(marker):
    connection = connections["default"]
    name = connection.settings_dict["NAME"]
    with connection.cursor() as cursor:   # transactional: rolled back
        cursor.execute(f"COMMENT ON DATABASE "
                       f"{connection.ops.quote_name(name)} IS %s", [marker])


@pytest.fixture
def canary(db, monkeypatch, tmp_path):
    """
    The test database as the campaign database: `canary` is registered as
    the SAME connection as `default` (what the script requires: operator
    lookup reads `default`), the marker comment is set inside the test
    transaction, and the run directory is `tmp_path`. If this database's
    name is not a canary name, the NAME check alone is re-pointed at
    exactly this name; every other guard runs unchanged.
    """
    default = connections["default"]
    name = default.settings_dict["NAME"]
    assert name != campaign.PRODUCTION_DATABASE
    if not REAL_PATTERN.match(name):
        monkeypatch.setattr(campaign, "NAME_PATTERN",
                            re.compile("^" + re.escape(name) + "$"))
    databases = {"default": dict(default.settings_dict)}
    monkeypatch.setattr(campaign, "_databases", lambda: databases)
    _set_marker(campaign.MARKER)
    args = campaign.parse_args([
        "plan", "--db", name, "--port", str(default.settings_dict["PORT"]),
        "--run-dir", str(tmp_path)])
    return {"args": args, "databases": databases, "name": name}


def as_command(args, command, **extra):
    out = campaign.parse_args([command, "--db", args.db, "--port",
                               str(args.port), "--run-dir", args.run_dir]
                              + _extra(command, extra))
    return out


def _extra(command, extra):
    argv = []
    for key, value in extra.items():
        flag = "--" + key.replace("_", "-")
        if value is True:
            argv.append(flag)
        elif value is not None:
            argv += [flag, str(value)]
    return argv


def execute(args, stage, language=None, resume=None, phrase=True):
    return campaign.parse_args(
        ["execute", "--db", args.db, "--port", str(args.port), "--run-dir",
         args.run_dir, "--stage", stage]
        + (["--language", language] if language else [])
        + (["--resume", str(resume)] if resume else [])
        + (["--owner-authorized-campaign", campaign.AUTHORIZATION_PHRASE]
           if phrase else []))


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv(campaign.LIVE_FLAG, "1")


@pytest.fixture
def prepared(canary, fake):
    summary = campaign.seed(as_command(canary["args"], "prepare"), A)
    return {**canary, "summary": summary}


# ═════════════════════════════════════════════════════════════
# Guards: production-looking targets refused, nothing written
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("argv,needle", [
    (["plan", "--db", "neondb"], "production name"),
    (["plan", "--db", "learnlm_g95_canary", "--host",
      "ep-quiet-sky-123456.us-east-2.aws.neon.tech"], "neon.tech endpoint"),
    (["plan", "--db", "learnlm_g95_canary", "--host", "10.1.2.3"],
     "not loopback"),
    (["plan", "--db", "learnlm_db"], "does not match"),
    (["prepare", "--db", "learnlm_g95_canary; drop"], "does not match"),
    (["execute", "--db", "learnlm_g95_canary", "--stage", "certify",
      "--language", "python"], "--owner-authorized-campaign"),
])
def test_main_refuses_before_anything_is_touched(argv, needle, capsys,
                                                 monkeypatch):
    monkeypatch.delenv(campaign.LIVE_FLAG, raising=False)
    before = dict(os.environ)
    import dotenv
    loader = dotenv.load_dotenv
    assert campaign.main(argv) == campaign.EXIT_REFUSED
    out = json.loads(capsys.readouterr().out)
    assert needle in out["refused"]
    assert dict(os.environ) == before            # no redirect, no blanking
    assert dotenv.load_dotenv is loader           # .env loader untouched


@pytest.mark.parametrize("name", ["RENDER", "DATABASE_URL"])
def test_a_production_shell_is_refused(name, monkeypatch):
    monkeypatch.setenv(name, "1")
    args = campaign.parse_args(["plan"])
    with pytest.raises(campaign.Refused, match="production environment"):
        campaign.check_arguments(args)


def test_debug_false_is_refused(monkeypatch):
    monkeypatch.setenv("DJANGO_DEBUG", "false")
    with pytest.raises(campaign.Refused, match="DJANGO_DEBUG"):
        campaign.check_arguments(campaign.parse_args(["status"]))


@pytest.mark.django_db
def test_a_database_without_the_marker_is_refused(canary):
    _set_marker("someone else's database")
    before = snapshot()
    with pytest.raises(campaign.Refused, match="marker"):
        campaign.seed(as_command(canary["args"], "prepare"), A)
    assert snapshot() == before


@pytest.mark.parametrize("change,needle", [
    ({"NAME": "learnlm_g95_canary_other"}, "different"),
    ({"NAME": "neondb"}, "production"),
    ({"HOST": "ep-x.neon.tech"}, "neon"),
    ({"HOST": "10.0.0.7"}, "different"),
])
@pytest.mark.django_db
def test_default_and_campaign_alias_must_be_the_same_local_database(
        canary, change, needle):
    canary["databases"]["canary"] = {**canary["databases"]["default"],
                                     **change}
    before = snapshot()
    with pytest.raises(campaign.Refused) as error:
        campaign.seed(as_command(canary["args"], "prepare"))
    assert needle in str(error.value).lower()
    assert snapshot() == before


@pytest.mark.django_db
def test_a_default_alias_elsewhere_is_refused(canary):
    canary["databases"]["canary"] = dict(canary["databases"]["default"])
    canary["databases"]["default"]["NAME"] = "learnlm_db"
    before = snapshot()
    with pytest.raises(campaign.Refused):
        campaign.seed(as_command(canary["args"], "prepare"))
    assert snapshot() == before


@pytest.mark.django_db
def test_any_other_alias_is_refused(canary):
    canary["databases"]["oracle"] = dict(canary["databases"]["default"])
    with pytest.raises(campaign.Refused, match="exactly 'default' and"):
        campaign.verify_campaign_target(canary["args"], alias=A)


def test_the_network_guard_refuses_other_hosts_before_any_connection():
    with campaign.NetworkGuard() as guard:
        guard.allow_host(CE_HOST)
        with pytest.raises(socket.gaierror, match="canary network guard"):
            socket.getaddrinfo("example.invalid", 443)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with pytest.raises(ConnectionRefusedError,
                               match="canary network guard"):
                sock.connect(("203.0.113.5", 443))     # TEST-NET-3
        finally:
            sock.close()
        assert guard.refused == ["example.invalid", "203.0.113.5"]
    assert socket.getaddrinfo.__module__ == "socket"   # restored


# ═════════════════════════════════════════════════════════════
# prepare + plan (no network, plan writes nothing)
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_prepare_and_plan_succeed_on_a_local_database(prepared, fake):
    summary = prepared["summary"]
    question = Question.objects.get(pk=summary["question_id"])
    assert question.title == campaign.QUESTION_TITLE
    assert question.status == Question.STATUS_DRAFT
    version = QuestionVersion.objects.get(pk=summary["version_id"])
    assert version.question_id == question.pk
    accounts = summary["accounts"]
    assert len(set(accounts.values())) == 4           # author + 3 people
    users = get_user_model().objects.filter(username__in=accounts.values())
    assert all(u.is_staff and u.email.endswith("@sparklm.invalid")
               for u in users)
    references = ReferenceSolution.objects.filter(question=question)
    assert sorted(r.language for r in references) == sorted(FIVE)
    mutants = json.loads(pathlib.Path(summary["mutant_file"])
                         .read_text(encoding="utf-8"))
    assert mutants["question"] == question.pk
    original = json.loads(campaign.MUTANTS_FILE.read_text(encoding="utf-8"))
    assert original["question"] == 0                  # the reviewed file
    assert not list(pathlib.Path(prepared["args"].run_dir)
                    .glob("reference-*.txt"))         # no answer key left

    before = snapshot()
    plan = campaign.cmd_plan(as_command(prepared["args"], "plan"), A)
    assert snapshot() == before                       # plan writes nothing
    assert fake.calls == []                           # and sends nothing
    assert plan["result"].startswith("PLAN OK"), plan["problems"]
    for language in FIVE:
        entry = plan["certify"][language]
        assert (entry["planned"], entry["cap"]) == (36, 40)
        assert entry["plan_only_said_no_request"]
    assert plan["oracle"]["planned"] == 24 and plan["oracle"]["cap"] == 28
    assert plan["oracle"]["dry_run"].startswith("PENDING")
    assert plan["gate"]["planned_worst"] == 65 and plan["gate"]["cap"] == 70
    assert plan["gate"]["structural_check"].startswith("STRUCTURAL OK")
    budget = plan["budget"]
    assert (budget["expected_submissions"], budget["worst_case_plan"],
            budget["cap_total"]) == (220, 269, 298)
    assert (budget["expected_cost"], budget["worst_case_plan_cost"],
            budget["cap_cost"]) == ("$0.37", "$0.46", "$0.51")
    assert len(plan["live_commands"]) == 7
    for line in plan["underlying_commands"]:
        assert f"--alias {A}" in line and "--max-submissions" in line
    assert all('"QP-G95 canary 298"' in c for c in plan["live_commands"])


@pytest.mark.django_db
def test_prepare_runs_once_per_database(prepared):
    before = snapshot()
    with pytest.raises(campaign.Refused, match="already exists"):
        campaign.seed(as_command(prepared["args"], "prepare"), A)
    assert snapshot() == before


# ═════════════════════════════════════════════════════════════
# execute: both authorisations, the ceiling, resume
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("phrase,flag", [(False, None), (True, None),
                                         (False, "1"), (True, "yes")])
@pytest.mark.django_db
def test_execute_refuses_without_both_authorisations(prepared, fake,
                                                     monkeypatch, phrase,
                                                     flag):
    if flag is None:
        monkeypatch.delenv(campaign.LIVE_FLAG, raising=False)
    else:
        monkeypatch.setenv(campaign.LIVE_FLAG, flag)
    args = execute(prepared["args"], "certify", "python", phrase=phrase)
    before = snapshot()
    with pytest.raises(campaign.Refused, match="live execution refused"):
        campaign.check_arguments(args)
    with pytest.raises(campaign.Refused, match="live execution refused"):
        campaign.cmd_execute(args, A)
    assert fake.calls == [] and snapshot() == before


@pytest.mark.django_db
def test_a_wrong_phrase_is_refused(prepared, fake, live):
    args = execute(prepared["args"], "certify", "python", phrase=False)
    args.owner_authorized_campaign = "QP-G95 canary 500"
    with pytest.raises(campaign.Refused):
        campaign.cmd_execute(args, A)
    assert fake.calls == []


def _run_stage(args, stage, language=None, resume=None):
    with campaign.NetworkGuard() as guard:
        guard.allow_host(CE_HOST)
        return campaign.cmd_execute(execute(args, stage, language, resume), A)


@pytest.mark.django_db
def test_the_whole_campaign_on_the_mocked_judge0_stays_within_298(
        prepared, fake, live):
    missing = {lang: toolchain_blocker(lang) for lang in FIVE
               if toolchain_blocker(lang)}
    if missing:
        pytest.fail(f"languages NOT exercised: {missing}")
    args = prepared["args"]
    # Order: the Oracle needs python certified; the gate needs the Oracle.
    with pytest.raises(campaign.Refused, match="python certification"):
        _run_stage(args, "oracle")
    assert fake.posts == 0

    for n, language in enumerate(FIVE, 1):
        result = _run_stage(args, "certify", language)
        assert result["outcome"] == "COMPLETED", result["detail"]
        assert f"--alias {A}" in result["command"]
        assert "--max-submissions 40" in result["command"]
        assert result["provenance"].startswith("INJECTED-HTTP")
        assert fake.posts == 36 * n
        assert result["ledger_run"]["possibly_billed"] == 36
    with pytest.raises(campaign.Refused, match="after the Oracle"):
        _run_stage(args, "gate")
    with pytest.raises(campaign.Refused, match="already COMPLETED"):
        _run_stage(args, "certify", "python")
    assert fake.posts == 180

    oracle = _run_stage(args, "oracle")
    assert oracle["outcome"] == "COMPLETED", oracle["detail"]
    assert "--max-submissions 28" in oracle["command"]
    assert fake.posts == 180 + 24
    assert OracleExecution.objects.filter(status="SUCCESS").count() == 24

    gate = _run_stage(args, "gate")
    assert gate["outcome"] == "COMPLETED", gate["detail"]
    assert "--max-submissions 70" in gate["command"]
    gate_posts = fake.posts - 204
    assert 16 <= gate_posts <= 65
    assert gate_posts == 16                           # QP-G94 measurement
    assert QualityRun.objects.get().verdict == "PASS"

    status = campaign.cmd_status(as_command(args, "status"), A)
    assert status["exposure"]["possibly_billed"] == fake.posts == 220
    assert status["exposure"]["reserved_unfinished"] == 0
    assert status["exposure"]["exposure"] <= campaign.CAMPAIGN_CEILING == 298
    assert [r["terminal"] for r in status["ledger_runs"]] == \
        ["COMPLETED"] * 7
    for run in status["ledger_runs"]:
        assert run["provenance"].startswith("INJECTED-HTTP")
        assert "token" not in json.dumps(run).lower().replace(
            "pending_tokens", "")
    for language in FIVE:
        (entry,) = status["certifications"][language]
        assert entry["verdict"] == "PASS"
        assert entry["provenance"].startswith("INJECTED-HTTP")
    assert "not production certification" in status["scope"]


@pytest.mark.django_db
def test_the_ceiling_refuses_a_stage_that_could_exceed_it(prepared, fake,
                                                          live, monkeypatch):
    args = prepared["args"]
    monkeypatch.setattr(campaign, "CAMPAIGN_CEILING", 39)
    before = snapshot()
    with pytest.raises(campaign.Refused, match="campaign ceiling"):
        _run_stage(args, "certify", "python")
    assert fake.calls == [] and snapshot() == before  # nothing sent/opened

    monkeypatch.setattr(campaign, "CAMPAIGN_CEILING", 76)
    assert _run_stage(args, "certify", "python")["outcome"] == "COMPLETED"
    assert fake.posts == 36

    monkeypatch.setattr(campaign, "CAMPAIGN_CEILING", 75)   # 36 + 40 > 75
    posts = fake.posts
    with pytest.raises(campaign.Refused, match="campaign ceiling"):
        _run_stage(args, "certify", "javascript")
    assert fake.posts == posts
    _q, version = campaign.find_canary(A)
    runs = campaign.ledger_runs(A)
    monkeypatch.setattr(campaign, "CAMPAIGN_CEILING", 76)   # exactly fits
    campaign.check_stage_admissible(
        execute(args, "certify", "javascript"), "certify", "javascript",
        version, runs)


@pytest.mark.django_db
def test_an_incomplete_stage_prints_the_exact_resume_command(prepared, fake,
                                                             live):
    args = prepared["args"]

    def outage(token, k):                 # the provider is down for #5
        if token.startswith("00000005"):
            return Resp(None, 503, "<html>upstream</html>")
        return None

    fake.on_poll = outage
    with pytest.raises(campaign.Incomplete) as stopped:
        _run_stage(args, "certify", "python")
    fake.on_poll = None                   # the provider recovers
    report = json.loads(str(stopped.value))
    run_id = report["ledger_run"]["run_id"]
    assert report["outcome"] == "INCOMPLETE"
    assert report["ledger_run"]["terminal"] == "UNFINISHED"
    expected = campaign.script_command(args, "certify", "python", run_id)
    assert report["next"]["resume"] == expected
    assert f"--resume {run_id}" in expected
    assert '--owner-authorized-campaign "QP-G95 canary 298"' in expected
    posts = fake.posts
    assert posts == 5
    assert not LanguageCertification.objects.exclude(
        runtime_identity__provider="local-standin").exists()

    # A new run is never started in place of the unfinished one.
    with pytest.raises(campaign.Refused) as refused:
        _run_stage(args, "certify", "python")
    assert expected in str(refused.value)
    assert fake.posts == posts

    # The unfinished run reserves its whole budget against the ceiling.
    exposure = campaign.exposure(campaign.ledger_runs(A))
    assert exposure["exposure"] == 40

    resumed = _run_stage(args, "certify", "python", resume=run_id)
    assert resumed["outcome"] == "COMPLETED", resumed["detail"]
    assert f"--resume {run_id}" in resumed["command"]
    assert fake.posts == 36                           # nothing paid twice
    journal = campaign.read_journal(as_command(args, "status"))
    assert [e["outcome"] for e in journal] == ["INCOMPLETE", "COMPLETED"]
    assert journal[1]["resumed"] is True


@pytest.mark.django_db
def test_resume_of_a_foreign_run_is_refused(prepared, fake, live):
    with pytest.raises(campaign.Refused, match="not an unfinished"):
        _run_stage(prepared["args"], "certify", "python",
                   resume="00000000-0000-4000-8000-000000000000")
    assert fake.calls == []


# ═════════════════════════════════════════════════════════════
# Opt-in: the real bootstrap in a subprocess (fresh database)
# ═════════════════════════════════════════════════════════════

@pytest.mark.skipif(not os.environ.get("QPG95_CANARY_E2E_DB"),
                    reason="opt-in: set QPG95_CANARY_E2E_DB to a NEW "
                           "canary database name (it is created, not "
                           "dropped)")
def test_prepare_and_plan_end_to_end_in_a_fresh_process(tmp_path):
    name = os.environ["QPG95_CANARY_E2E_DB"]
    assert REAL_PATTERN.match(name)
    port = os.environ.get("TEST_POSTGRES_PORT", "5432")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("POSTGRES_", "PYTEST", "DJANGO_"))}
    env["JUDGE0_URL"] = f"https://{CE_HOST}"
    results = {}
    for command in ("prepare", "plan", "status"):
        done = subprocess.run(
            [sys.executable, str(SCRIPT), command, "--db", name, "--port",
             port, "--run-dir", str(tmp_path)],
            cwd=str(settings.BASE_DIR), env=env, capture_output=True,
            text=True, encoding="utf-8", timeout=900)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
        results[command] = json.loads(done.stdout)
    assert results["plan"]["result"]["result"].startswith("PLAN OK")
    assert results["status"]["result"]["exposure"]["exposure"] == 0


def test_the_owner_commands_name_the_canary_alias_and_exact_caps(tmp_path):
    caps = {"certify": "40", "oracle": "28", "gate": "70"}
    for stage, cap in caps.items():
        argv = campaign.underlying_command(stage, "python", 7, "u", tmp_path)
        assert argv[argv.index("--alias") + 1] == "canary"
        assert argv[argv.index("--max-submissions") + 1] == cap
        assert "--resume" not in argv
    argv = campaign.underlying_command("gate", "python", 7, "u", tmp_path,
                                       resume="R")
    assert argv[-2:] == ["--resume", "R"]
    assert campaign.CAMPAIGN_CEILING == 5 * 40 + 28 + 70 == 298
