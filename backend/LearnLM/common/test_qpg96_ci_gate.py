"""
QP-G96 GR-208 / GR-217 / GR-218: CI must run on release candidates, and its
dependency audit must not be weakened quietly.

GR-208 found three things wrong at once:

1. CI ran only on pull requests to main and pushes to main. QP-G94 and
   QP-G95 were pushed as feature branches with no PR, so CI never ran on
   either release candidate, and nothing said so.
2. The dependency audit ignored two advisories with "EXPIRES: 2026-10-01"
   written in a YAML comment. Nothing enforced the date, so both stayed
   ignored for almost three months after they expired.
3. Audited exactly as CI runs it, the pinned requirements carried 70
   advisory rows (66 unique advisories) in five packages. The PR's CI would
   have failed on its first run whatever the code did.

The independent review of the first fix (Agent F, FR-01) showed that the
original tests checked trigger keys and step strings only: switching the
audit to `continue-on-error`, giving a job an `if:`, adding a `paths`
filter, or pointing the gate at the wrong requirements file all left them
green. This module therefore pins the workflow STRUCTURE, the gate's
rules, the retired packages and the security floors. It reads files only:
no network, no database, no GitHub token.

The second review round (N-01) showed the gate's inspection failing open:
a skipped package, an empty dependency list, renamed JSON keys or an
excepted advisory missing from the output all ended in exit 0, so the
premise and sunset checks could pass without checking anything. Section 5b
pins the fail-closed behaviour. Its other survivors (N-02: a gated job
waiting for the main-only smoke job, a cron that never fires, a sunset
grace period, a relabelled Pillow premise, a silent expiry warning) each
have a test here too.
"""

import datetime as dt
import importlib.util
import json
import re
from pathlib import Path

import pytest
import yaml
from packaging.specifiers import SpecifierSet
from packaging.version import Version

REPO = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
SCHEDULED = WORKFLOWS / "dependency-audit.yml"
RENDER = REPO / "render.yaml"
GATE = REPO / "scripts" / "pip_audit_gate.py"
EXCEPTIONS = REPO / "backend" / "pip-audit-exceptions.json"
REQUIREMENTS = REPO / "backend" / "requirements.txt"
BACKEND = REPO / "backend" / "LearnLM"

TODAY = dt.date(2026, 12, 25)
GATED_JOBS = ("backend-tests", "dependency-audit", "frontend-build")
GATE_RUN = "python scripts/pip_audit_gate.py"


def load_gate():
    spec = importlib.util.spec_from_file_location("qpg96_pip_audit_gate", GATE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate():
    return load_gate()


def read_workflow(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    # YAML 1.1, which PyYAML implements, reads the bare key `on` as True.
    return doc, doc.get("on", doc.get(True))


def read_ci():
    return read_workflow(CI)


def step_runs(job, path=CI):
    doc, _ = read_workflow(path)
    return [step.get("run", "") for step in doc["jobs"][job]["steps"]]


def entry(**overrides):
    base = {
        "id": "CVE-2026-0001",
        "package": "example",
        "premise": "no-fixed-release",
        "reason": "Not reachable: SparkLM never calls the affected function at all.",
        "added": "2026-12-01",
        "expires": "2027-01-31",
        "on_expiry": "upgrade example",
    }
    base.update(overrides)
    return base


def sunset(**overrides):
    base = {
        "package": "examplefork",
        "reason": "A temporary fork whose maintainers stop fixing it on the sunset date.",
        "added": "2026-12-01",
        "sunset": "2027-05-31",
        "on_sunset": "drop the dependency that pulls it in",
    }
    base.update(overrides)
    return base


def backend_sources():
    """Application code only: tests describe the retired packages by name."""
    for path in BACKEND.rglob("*.py"):
        if path.name.startswith("test") or "migrations" in path.parts:
            continue
        yield path


def github_glob(pattern, name):
    """GitHub branch-filter semantics: `*` stops at '/', `**` crosses it."""
    regex = re.escape(pattern).replace(r"\*\*", "\0").replace(r"\*", "[^/]*").replace("\0", ".*")
    return re.fullmatch(regex, name) is not None


def ci_runs_on_push_to(branch):
    _, on = read_ci()
    push = on["push"] or {}
    if "branches" in push:
        return any(github_glob(p, branch) for p in push["branches"])
    if "branches-ignore" in push:
        return not any(github_glob(p, branch) for p in push["branches-ignore"])
    return True


# ── 1. CI runs on release candidates, whatever they are called ──────────

@pytest.mark.parametrize("branch", [
    "main",
    "qp/g96-real-certification-release",
    "qp1-question-readiness",          # real names from this repository's history
    "qp-language-complete",
    "rc/u1-u2a-combined",
    "fix/gr83-evidence-hygiene",
])
def test_ci_runs_on_every_pushed_branch(branch):
    assert ci_runs_on_push_to(branch), (
        f"a push to {branch!r} would not run CI; GR-208 was two release "
        f"candidates pushed with no CI run at all"
    )


def test_only_backup_snapshots_are_excluded():
    assert not ci_runs_on_push_to("backup/qp-g95-wip-2026-12-19")


def test_ci_still_runs_on_pull_requests_to_main():
    _, on = read_ci()

    assert "main" in on["pull_request"]["branches"]


def test_ci_can_be_rerun_by_hand():
    _, on = read_ci()

    assert "workflow_dispatch" in on


def test_triggers_have_no_path_filters():
    """A `paths` filter makes CI skip pushes that touch nothing listed (F05)."""
    _, on = read_ci()

    for event in ("push", "pull_request"):
        config = on.get(event) or {}
        assert not ({"paths", "paths-ignore"} & set(config)), f"{event} has a paths filter"


def test_gated_jobs_can_be_neither_skipped_nor_allowed_to_fail():
    """
    The review's surviving mutants F02, F03, F04 and F06: an `if:` that
    limits a job to pull requests brings GR-208 back for branch pushes, and
    `continue-on-error` turns a red audit green.
    """
    doc, _ = read_ci()

    for name in GATED_JOBS:
        job = doc["jobs"][name]
        assert "if" not in job, f"{name} has a job-level if:"
        assert "continue-on-error" not in job, f"{name} may fail without failing CI"
        for step in job["steps"]:
            label = step.get("name") or step.get("uses") or step.get("run", "")[:40]
            assert "if" not in step, f"{name} / {label} has a step-level if:"
            assert "continue-on-error" not in step, f"{name} / {label} may fail silently"


def test_gated_jobs_wait_only_for_other_gated_jobs():
    """
    Review N-02 (R03): a gated job that `needs` the main-only smoke job is
    skipped on every other push, and GitHub reports a skipped job as a
    success, even for a required check.
    """
    doc, _ = read_ci()

    for name in GATED_JOBS:
        needs = doc["jobs"][name].get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        assert set(needs) <= set(GATED_JOBS), f"{name} waits for {needs}"


def test_only_the_production_smoke_test_is_conditional():
    doc, _ = read_ci()

    conditional = sorted(name for name, job in doc["jobs"].items() if "if" in job)
    assert conditional == ["deployment-smoke"]


def test_deployment_smoke_stays_limited_to_pushes_to_main():
    """Widening the push trigger must not point the production smoke test at
    every branch."""
    doc, _ = read_ci()
    condition = doc["jobs"]["deployment-smoke"]["if"]

    assert "github.event_name == 'push'" in condition
    assert "github.ref == 'refs/heads/main'" in condition


def test_the_workflow_token_is_read_only():
    doc, _ = read_ci()

    assert doc.get("permissions") == {"contents": "read"}
    for name, job in doc["jobs"].items():
        assert "permissions" not in job, f"{name} widens the token"


def test_the_backend_job_runs_the_test_suite():
    assert any("pytest groups common" in run for run in step_runs("backend-tests"))


# ── 2. The audit runs through the gate, on the file production installs ─

def test_the_dependency_audit_runs_through_the_gate():
    runs = [run.strip() for run in step_runs("dependency-audit")]

    assert GATE_RUN in runs


def pip_audit_pins(path):
    runs = [run.strip() for run in step_runs("dependency-audit", path)]
    return [run.removeprefix("pip install pip-audit==") for run in runs
            if run.startswith("pip install pip-audit")]


def test_both_audit_workflows_install_the_pip_audit_the_gate_reads(gate):
    """Review N-01: the inspection checks one release's JSON layout; an
    unpinned install could change that layout under the gate."""
    assert pip_audit_pins(CI) == [gate.PIP_AUDIT_VERSION]
    assert pip_audit_pins(SCHEDULED) == [gate.PIP_AUDIT_VERSION]
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", gate.PIP_AUDIT_VERSION)


def test_both_audit_jobs_have_a_time_limit():
    """Review N-08: the gate resolves dependencies twice over the network; a
    stalled request must not hold the check for GitHub's six-hour default."""
    for path in (CI, SCHEDULED):
        doc, _ = read_workflow(path)
        limit = doc["jobs"]["dependency-audit"].get("timeout-minutes")

        assert isinstance(limit, int) and 0 < limit <= 30, path.name


def test_the_gate_audits_exactly_what_render_installs(gate):
    """F01: pointing the gate at another file leaves production unaudited."""
    render = yaml.safe_load(RENDER.read_text(encoding="utf-8"))
    web = [s for s in render["services"] if s.get("type") == "web"]

    assert gate.DEFAULT_REQUIREMENTS == REPO / "backend" / "requirements.txt"
    assert len(web) == 1
    assert web[0]["rootDir"] == "backend"
    assert "pip install -r requirements.txt" in web[0]["buildCommand"]


def test_no_workflow_bypasses_the_gate():
    """Inline ignores are how the expired exceptions survived. A dry-run flag
    in CI would skip the audit entirely."""
    offenders = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if "--ignore-vuln" in code or "--check-only" in code:
                offenders.append(f"{path.name}:{number}")

    assert offenders == []


def test_the_audit_also_runs_on_a_schedule():
    """FR-02: dates must be judged even when nobody pushes."""
    doc, on = read_workflow(SCHEDULED)
    job = doc["jobs"]["dependency-audit"]

    assert on["schedule"] and on["schedule"][0]["cron"]
    assert "workflow_dispatch" in on
    assert GATE_RUN in [run.strip() for run in step_runs("dependency-audit", SCHEDULED)]
    assert doc.get("permissions") == {"contents": "read"}
    assert "timeout-minutes" in job
    assert "if" not in job and "continue-on-error" not in job
    for step in job["steps"]:
        assert "if" not in step and "continue-on-error" not in step


def test_the_schedule_is_a_weekly_cron_that_can_fire():
    """Review N-02 (R04): "0 4 31 2 *" is valid cron and never fires."""
    _, on = read_workflow(SCHEDULED)
    fields = on["schedule"][0]["cron"].split()

    assert len(fields) == 5
    minute, hour, day, month, weekday = fields
    assert minute.isdigit() and 0 <= int(minute) <= 59
    assert hour.isdigit() and 0 <= int(hour) <= 23
    assert (day, month) == ("*", "*")
    assert weekday.isdigit() and 0 <= int(weekday) <= 6


def test_the_schedule_avoids_the_maintenance_windows():
    """03:00-03:45 and 17:00-17:45 UTC belong to the maintenance sweep and the
    question-bank validation."""
    _, on = read_workflow(SCHEDULED)
    minute, hour = on["schedule"][0]["cron"].split()[:2]

    assert hour.isdigit() and int(hour) not in (3, 17)


def test_the_gate_cannot_be_given_a_fake_date():
    """CI must judge expiry against the real date."""
    source = GATE.read_text(encoding="utf-8")

    assert "--today" not in source
    assert "datetime.now(dt.timezone.utc)" in source


# ── 3. The gate's rules for the file ────────────────────────────────────

def test_a_valid_exception_is_accepted(gate):
    data = {"exceptions": [entry()]}

    assert gate.validate(data, TODAY) == data["exceptions"]


def test_an_empty_file_is_accepted(gate):
    assert gate.validate_file({"exceptions": []}, TODAY) == ([], [])


def test_an_expired_exception_is_refused(gate):
    with pytest.raises(gate.GateError, match="EXPIRED on 2026-12-24"):
        gate.validate({"exceptions": [entry(expires="2026-12-24")]}, TODAY)


def test_an_exception_still_applies_on_its_expiry_day(gate):
    assert gate.validate({"exceptions": [entry(expires="2026-12-25")]}, TODAY)


def test_the_window_is_capped(gate):
    at_cap = entry(added="2026-12-01", expires="2027-03-31")  # 120 days
    over = entry(added="2026-12-01", expires="2027-04-01")    # 121 days

    assert gate.validate({"exceptions": [at_cap]}, TODAY)
    with pytest.raises(gate.GateError, match="maximum is 120"):
        gate.validate({"exceptions": [over]}, TODAY)


@pytest.mark.parametrize("field", ["id", "package", "premise", "reason", "added", "expires", "on_expiry"])
def test_every_required_field_is_enforced(gate, field):
    with pytest.raises(gate.GateError, match=field):
        gate.validate({"exceptions": [entry(**{field: "  "})]}, TODAY)


def test_the_premise_must_be_a_known_one(gate):
    with pytest.raises(gate.GateError, match="premise must be one of"):
        gate.validate({"exceptions": [entry(premise="trust me")]}, TODAY)


def test_a_placeholder_reason_is_refused(gate):
    with pytest.raises(gate.GateError, match="reason is shorter"):
        gate.validate({"exceptions": [entry(reason="not exploitable")]}, TODAY)


def test_an_exception_added_in_the_future_is_refused(gate):
    with pytest.raises(gate.GateError, match="in the future"):
        gate.validate({"exceptions": [entry(added="2026-12-27", expires="2027-01-31")]}, TODAY)


def test_an_entry_dated_one_day_ahead_of_utc_is_accepted(gate):
    """FR-10: committed in India before 05:30 IST, the date is a day ahead of UTC."""
    assert gate.validate({"exceptions": [entry(added="2026-12-26", expires="2027-01-31")]}, TODAY)


def test_a_duplicate_id_is_refused(gate):
    with pytest.raises(gate.GateError, match="duplicate"):
        gate.validate({"exceptions": [entry(), entry()]}, TODAY)


@pytest.mark.parametrize("bad", ["pillow", "cve-2026-1", "CVE 2026 1", "-X", "CVE-2026-0001\n"])
def test_an_id_that_is_not_an_advisory_id_is_refused(gate, bad):
    """Includes a trailing newline, which `re.match`'s `$` used to accept (FR-10)."""
    with pytest.raises(gate.GateError, match="advisory id"):
        gate.validate({"exceptions": [entry(id=bad)]}, TODAY)


@pytest.mark.parametrize("bad", ["31/01/2027", "20270131", "2027-W05-1", "2027-02-30"])
def test_a_date_that_is_not_yyyy_mm_dd_is_refused(gate, bad):
    with pytest.raises(gate.GateError, match="date"):
        gate.validate({"exceptions": [entry(expires=bad)]}, TODAY)


def test_exceptions_must_be_a_list(gate):
    with pytest.raises(gate.GateError, match="must be a list"):
        gate.validate({"exceptions": {"id": "CVE-2026-0001"}}, TODAY)


def test_an_unknown_top_level_key_is_refused(gate):
    """A misspelt "sunsets" must not silently switch sunsets off."""
    with pytest.raises(gate.GateError, match="unknown top-level key"):
        gate.validate_file({"exceptions": [], "sunset": [sunset()]}, TODAY)


def test_every_problem_is_reported_in_one_run(gate):
    data = {"exceptions": [
        entry(id="CVE-2026-0001", expires="2026-01-01", added="2025-12-01"),
        entry(id="CVE-2026-0002", reason="short"),
    ], "sunsets": [sunset(sunset="2026-01-01")]}

    with pytest.raises(gate.GateError) as caught:
        gate.validate_file(data, TODAY)

    message = str(caught.value)
    assert "CVE-2026-0001" in message and "CVE-2026-0002" in message and "examplefork" in message


def test_a_sunset_needs_every_field_and_a_sane_date(gate):
    for field in ("package", "reason", "added", "sunset", "on_sunset"):
        with pytest.raises(gate.GateError, match=field):
            gate.validate_file({"exceptions": [], "sunsets": [sunset(**{field: " "})]}, TODAY)
    with pytest.raises(gate.GateError, match="before added"):
        gate.validate_file({"exceptions": [], "sunsets": [sunset(sunset="2026-11-30")]}, TODAY)
    with pytest.raises(gate.GateError, match="duplicate package"):
        gate.validate_file({"exceptions": [], "sunsets": [sunset(), sunset(package="ExampleFork")]}, TODAY)


# ── 4. Reading the file (FR-10) ─────────────────────────────────────────

def write(tmp_path, data, *, encoding="utf-8", raw=None):
    path = tmp_path / "exceptions.json"
    if raw is not None:
        path.write_bytes(raw)
    else:
        path.write_text(json.dumps(data), encoding=encoding)
    return path


def test_a_utf8_bom_is_accepted(gate, tmp_path):
    """Windows PowerShell 5.1 writes one by default."""
    path = write(tmp_path, {"exceptions": [entry()]}, encoding="utf-8-sig")

    assert gate.validate(gate.load_exceptions(path), TODAY)


def test_a_utf16_file_is_a_refusal_not_a_crash(gate, tmp_path):
    path = write(tmp_path, {"exceptions": []}, encoding="utf-16")

    with pytest.raises(gate.GateError, match="not UTF-8"):
        gate.load_exceptions(path)


def test_duplicate_keys_are_refused(gate, tmp_path):
    raw = b'{"exceptions": [], "exceptions": []}'

    with pytest.raises(gate.GateError, match="duplicate key"):
        gate.load_exceptions(write(tmp_path, None, raw=raw))


# ── 5. Deciding (pip-audit) and inspecting (JSON) ───────────────────────

class FakeProcess:
    def __init__(self, stdout, returncode=1, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


def inspection(*deps):
    return json.dumps({"dependencies": list(deps), "fixes": []})


def dep(name, version, *vulns):
    return {"name": name, "version": version, "vulns": list(vulns)}


def vuln(vid, fixes=(), aliases=()):
    return {"id": vid, "fix_versions": list(fixes), "aliases": list(aliases), "description": "x"}


def current_file(tmp_path, *, exceptions=(), sunsets=(), days_left=30):
    """A file valid on the REAL date: main() judges dates against today, so
    fixed dates here would turn these tests into time bombs."""
    today = dt.datetime.now(dt.timezone.utc).date()
    for item in exceptions:
        item["added"] = str(today)
        item["expires"] = str(today + dt.timedelta(days=days_left))
    return write(tmp_path, {"exceptions": list(exceptions), "sunsets": list(sunsets)})


@pytest.fixture
def calls(gate, monkeypatch):
    """Record the decision audit (subprocess.call) and script the inspection
    (subprocess.run)."""
    record = {"decision": [], "inspection": [], "decision_status": 0,
              "inspection_stdout": inspection(dep("django", "5.2.20"))}

    def fake_call(command):
        record["decision"].append(command)
        return record["decision_status"]

    def fake_run(command, **kwargs):
        record["inspection"].append(command)
        return FakeProcess(record["inspection_stdout"])

    monkeypatch.setattr(gate.subprocess, "call", fake_call)
    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    return record


def test_the_decision_audit_is_strict_and_ignores_exactly_the_listed_ids(gate):
    command = gate.build_command(Path("reqs.txt"), [entry(id="CVE-2026-0001"), entry(id="GHSA-abcd-1234")])

    assert command[1:6] == ["-m", "pip_audit", "--strict", "--requirement", "reqs.txt"]
    assert command[6:] == ["--ignore-vuln", "CVE-2026-0001", "--ignore-vuln", "GHSA-abcd-1234"]


def test_the_inspection_applies_no_ignores(gate):
    command = gate.build_inspection_command(Path("reqs.txt"))

    assert "--ignore-vuln" not in command
    assert command[command.index("--format") + 1] == "json"


def test_the_inspection_is_strict_and_lists_aliases(gate):
    """Review N-01: without --strict a package pip-audit cannot audit is
    skipped and reads as "not resolved"; without aliases a GHSA-keyed
    exception cannot be matched to a CVE-filed advisory."""
    command = gate.build_inspection_command(Path("reqs.txt"))

    assert "--strict" in command
    assert command[command.index("--aliases") + 1] == "on"


def test_a_refused_file_never_reaches_the_decision_audit(gate, tmp_path, calls):
    path = write(tmp_path, {"exceptions": [entry(added="1999-12-01", expires="2000-01-01")]})

    assert gate.main(["--exceptions", str(path)]) == 2
    assert calls["decision"] == []


def test_a_refused_file_still_shows_the_audit_findings(gate, tmp_path, calls, capsys):
    """FR-11: one bad entry must not hide a new advisory on another package."""
    calls["inspection_stdout"] = inspection(dep("requests", "2.0.0", vuln("CVE-2026-9999", ["2.1.0"])))
    path = write(tmp_path, {"exceptions": [entry(added="1999-12-01", expires="2000-01-01")]})

    assert gate.main(["--exceptions", str(path)]) == 2
    assert "CVE-2026-9999" in capsys.readouterr().err


def test_check_only_validates_without_any_audit(gate, tmp_path, calls):
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path), "--check-only"]) == 0
    assert calls["decision"] == [] and calls["inspection"] == []


def test_a_failed_decision_audit_is_returned_unchanged(gate, tmp_path, calls):
    calls["decision_status"] = 1
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 1
    assert len(calls["decision"]) == 1 and calls["inspection"] == []


def test_a_clean_audit_passes(gate, tmp_path, calls):
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0001")))
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 0
    assert "CVE-2026-0001" in calls["decision"][0]


def test_a_published_fix_ends_a_no_fixed_release_exception(gate, tmp_path, calls):
    """FR-06, matched through an alias as pip-audit does."""
    calls["inspection_stdout"] = inspection(
        dep("example", "1.0", vuln("GHSA-xxxx-yyyy", ["1.1"], aliases=["CVE-2026-0001"])))
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 5


def test_a_deferred_fix_is_allowed_to_have_a_fix(gate, tmp_path, calls):
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0001", ["1.1"])))
    path = current_file(tmp_path, exceptions=[entry(premise="fix-deferred")])

    assert gate.main(["--exceptions", str(path)]) == 0


def test_a_passed_sunset_fails_while_the_package_is_resolved(gate, tmp_path, calls):
    """FR-03: the temporary-fork date is enforced, not prose."""
    calls["inspection_stdout"] = inspection(dep("Example_Fork", "3.13.0"))
    path = current_file(tmp_path, sunsets=[sunset(package="example-fork", added="2025-01-01", sunset="2025-06-01")])

    assert gate.main(["--exceptions", str(path)]) == 3


def test_a_passed_sunset_is_fine_once_the_package_is_gone(gate, tmp_path, calls):
    calls["inspection_stdout"] = inspection(dep("unrelated", "1.0"))
    path = current_file(tmp_path, sunsets=[sunset(package="example-fork", added="2025-01-01", sunset="2025-06-01")])

    assert gate.main(["--exceptions", str(path)]) == 0


def test_an_approaching_sunset_warns(gate, tmp_path, calls, capsys):
    today = dt.datetime.now(dt.timezone.utc).date()
    calls["inspection_stdout"] = inspection(dep("examplefork", "1.0"))
    path = current_file(tmp_path, sunsets=[sunset(added=str(today), sunset=str(today + dt.timedelta(days=10)))])

    assert gate.main(["--exceptions", str(path)]) == 0
    assert "::warning::examplefork" in capsys.readouterr().out


def test_a_sunset_holds_on_its_day_and_fails_the_day_after(gate):
    """Review N-02 (R07): no grace period after the sunset. The warning
    window is 30 days."""
    deps = [dep("examplefork", "1.0")]

    def status(days_from_today):
        return gate.sunset_status(deps, [sunset(sunset=str(TODAY + dt.timedelta(days=days_from_today)))], TODAY)

    assert status(-1)[0] != []
    assert status(0) == ([], status(0)[1]) and len(status(0)[1]) == 1
    assert status(30)[0] == [] and len(status(30)[1]) == 1
    assert status(31) == ([], [])


@pytest.mark.parametrize("days_left, warned", [(10, True), (14, True), (15, False), (30, False)])
def test_an_exception_warns_in_its_last_fourteen_days(gate, tmp_path, calls, capsys, days_left, warned):
    """Review N-02 (F07/R12): the expiry warning had no test."""
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0001")))
    path = current_file(tmp_path, exceptions=[entry()], days_left=days_left)

    assert gate.main(["--exceptions", str(path)]) == 0
    assert ("::warning::pip-audit exception CVE-2026-0001" in capsys.readouterr().out) is warned


def test_an_unreadable_inspection_fails_closed(gate, tmp_path, calls):
    calls["inspection_stdout"] = "this is not json"
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 4


# ── 5b. The inspection proves something or fails closed (review N-01) ───

PROVES_NOTHING = {
    # F's probe P1: with --strict pip-audit writes no JSON for a package it
    # cannot audit; a skip entry must not read as "not resolved" either.
    "skipped package": {"dependencies": [{"name": "meteorjson", "skip_reason": "could not resolve"}]},
    "empty dependency list": {"dependencies": []},                     # P2 and mutant R08
    "no dependency key": {"deps": []},
    "not an object": [],
    "dependency without a version": {"dependencies": [{"name": "meteorjson", "vulns": []}]},
    "vulns key renamed": {"dependencies": [{"name": "pillow", "version": "13.0.0", "vulnerabilities": []}]},  # P3
    "fix_versions key renamed": {"dependencies": [dep("pillow", "13.0.0", {
        "id": "CVE-2026-0001", "fixes": ["13.0.1"], "aliases": []})]},                                        # P3
    "aliases missing": {"dependencies": [dep("pillow", "13.0.0", {
        "id": "CVE-2026-0001", "fix_versions": []})]},                                                         # P5
    "advisory without an id": {"dependencies": [dep("pillow", "13.0.0", {
        "fix_versions": [], "aliases": ["CVE-2026-0001"]})]},
}


@pytest.mark.parametrize("output", PROVES_NOTHING.values(), ids=PROVES_NOTHING.keys())
def test_an_inspection_that_proves_nothing_is_refused(gate, output):
    with pytest.raises(gate.InspectionError):
        gate.parse_inspection(output)


@pytest.mark.parametrize("output", PROVES_NOTHING.values(), ids=PROVES_NOTHING.keys())
def test_an_inspection_that_proves_nothing_fails_the_gate_closed(gate, tmp_path, calls, output):
    """
    Each of these ended in exit 0 before the fix (F's probes). The file holds
    no exception, only a passed sunset, so the inspection check alone can
    give exit 4. (With an exception in the file, the "advisory not reported"
    check would also give 4 and hide a broken inspection check: mutant R08
    survived exactly that way.)
    """
    calls["inspection_stdout"] = json.dumps(output)
    path = current_file(tmp_path, sunsets=[sunset(package="meteorjson", added="2025-01-01", sunset="2025-06-01")])

    assert gate.main(["--exceptions", str(path)]) == 4


def test_an_excepted_advisory_missing_from_the_output_fails_closed(gate, tmp_path, calls, capsys):
    """F's probe P4: a stale entry or incomplete output; the gate cannot tell
    which, so it fails and says both."""
    calls["inspection_stdout"] = inspection(dep("example", "1.0"))
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 4
    assert "does not report this advisory for example" in capsys.readouterr().out


def test_an_exception_must_be_reported_for_its_own_package(gate, tmp_path, calls):
    calls["inspection_stdout"] = inspection(dep("example", "1.0"), dep("other", "2.0", vuln("CVE-2026-0001")))
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 4


def test_an_exception_keyed_by_an_alias_is_matched(gate, tmp_path, calls):
    """P5 with aliases listed (as --aliases on guarantees): the GHSA-keyed
    entry matches the advisory pip-audit files under the CVE."""
    calls["inspection_stdout"] = inspection(
        dep("Example", "1.0", vuln("CVE-2026-0001", aliases=["GHSA-abcd-efgh-ijkl"])))
    path = current_file(tmp_path, exceptions=[entry(id="GHSA-abcd-efgh-ijkl")])

    assert gate.main(["--exceptions", str(path)]) == 0


def test_a_deferred_fix_with_no_fix_listed_is_a_false_premise(gate, tmp_path, calls):
    """The premise is checked both ways: "fix-deferred" claims a fix exists."""
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0001")))
    path = current_file(tmp_path, exceptions=[entry(premise="fix-deferred")])

    assert gate.main(["--exceptions", str(path)]) == 5


def test_a_duplicated_advisory_row_is_reported_once(gate):
    """pip-audit lists some advisories twice (orjson's four were). One
    exception, one message."""
    deps = [dep("example", "1.0", vuln("CVE-2026-0001", ["1.1"]), vuln("CVE-2026-0001", ["1.1"]))]

    unverified, false_premises = gate.check_exceptions(deps, [entry()])
    assert unverified == [] and len(false_premises) == 1


def test_each_exception_needs_its_own_advisory_reported(gate, tmp_path, calls, capsys):
    """Review R3-01 (S01): another advisory on the same package does not
    verify an exception. Two exceptions on one package; only B is reported."""
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0002")))
    path = current_file(tmp_path, exceptions=[entry(id="CVE-2026-0001"), entry(id="CVE-2026-0002")])

    assert gate.main(["--exceptions", str(path)]) == 4
    out = capsys.readouterr().out
    assert "exception CVE-2026-0001 (example): pip-audit does not report" in out
    assert "exception CVE-2026-0002" not in out


def test_disagreeing_duplicate_rows_count_any_listed_fix(gate, tmp_path, calls):
    """Review R3-01 (S02): when duplicate rows disagree, one listed fix makes
    the no-fixed-release premise false."""
    calls["inspection_stdout"] = inspection(
        dep("example", "1.0", vuln("CVE-2026-0001"), vuln("CVE-2026-0001", ["1.1"])))
    path = current_file(tmp_path, exceptions=[entry()])

    assert gate.main(["--exceptions", str(path)]) == 5


def test_an_unverified_exception_outranks_a_false_premise(gate, tmp_path, calls, capsys):
    """Review R3-01 (S03): exit 4 wins, and both problems are printed."""
    calls["inspection_stdout"] = inspection(dep("example", "1.0", vuln("CVE-2026-0002", ["1.1"])))
    path = current_file(tmp_path, exceptions=[entry(id="CVE-2026-0001"), entry(id="CVE-2026-0002")])

    assert gate.main(["--exceptions", str(path)]) == 4
    out = capsys.readouterr().out
    assert "exception CVE-2026-0001 (example): pip-audit does not report" in out
    assert "exception CVE-2026-0002 (example 1.0) says no fixed release exists" in out


def test_package_names_are_compared_normalised(gate):
    assert gate.normalize("Meteor_JSON.fork") == gate.normalize("meteor-json-fork")


# ── 6. The real exceptions file and what it relies on ───────────────────

def test_the_real_exceptions_file_is_well_formed(gate):
    """
    Structure and windows, judged on the day the newest entry was added, so
    this test does not start failing on a calendar date. Expiry against the
    real date is the audit jobs' responsibility (ci.yml and the weekly run).
    """
    data = gate.load_exceptions(EXCEPTIONS)
    dated = [e["added"] for e in data["exceptions"] + data.get("sunsets", [])]
    reference = max((dt.date.fromisoformat(d) for d in dated), default=TODAY)

    exceptions, sunsets = gate.validate_file(data, reference)
    assert exceptions == data["exceptions"]


def test_the_meteorjson_sunset_is_recorded(gate):
    """GR-218: Trail of Bits maintains the fork only until 2027-05-31."""
    sunsets = {s["package"]: s for s in gate.load_exceptions(EXCEPTIONS).get("sunsets", [])}

    assert sunsets["meteorjson"]["sunset"] == "2027-05-31"


def test_the_pillow_exception_keeps_its_true_premise(gate):
    """
    Review N-02 (R13): CVE-2026-137940 has no fixed release. Relabelled
    "fix-deferred", the entry would no longer fail the day Pillow publishes a
    fix. The real audit would refuse the relabelling too (a "fix-deferred"
    advisory with no fix listed is a false premise); this says so without
    the network. Once the entry is removed, there is nothing to check.
    """
    for item in gate.load_exceptions(EXCEPTIONS)["exceptions"]:
        if item["id"] == "CVE-2026-137940":
            assert item["package"] == "pillow"
            assert item["premise"] == "no-fixed-release"


def test_backend_never_uses_pil_imagemath():
    """
    The guard behind the pillow exception (CVE-2026-137940 has no fixed
    release). The advisory is reachable only through PIL.ImageMath. The
    first use of ImageMath makes the exception false, and this test says so.
    """
    users = [str(p.relative_to(REPO)) for p in backend_sources()
             if "ImageMath" in p.read_text(encoding="utf-8", errors="replace")]

    assert users == [], (
        f"PIL.ImageMath is now used in {users}; the pillow audit exception "
        f"in backend/pip-audit-exceptions.json no longer holds"
    )


# ── 7. Retired packages stay retired, security floors hold ──────────────

def requirement_specs():
    specs = {}
    for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name = re.split(r"[<>=!~\[;\s]", line, maxsplit=1)[0]
        specs[name.lower().replace("_", "-")] = line[len(name):].split(";")[0]
    return specs


def pinned(name):
    spec = requirement_specs()[name]
    assert spec.startswith("=="), f"{name} is expected to be pinned exactly, got {spec!r}"
    return Version(spec[2:].strip())


@pytest.mark.parametrize("retired", ["pypdf2", "langchain", "orjson"])
def test_retired_packages_stay_out_of_the_requirements(retired):
    assert retired not in requirement_specs()


def test_the_security_floors_hold():
    assert pinned("django") >= Version("5.2.20")
    assert pinned("djangorestframework") >= Version("3.18.2")
    assert pinned("pillow") >= Version("13.0.0")
    assert pinned("pypdf") >= Version("6.0.0")


def test_langsmith_cannot_fall_back_to_orjson():
    """
    langsmith 0.16.10 and below depend on orjson (four advisories, no fixed
    release); 0.16.11 switched to meteorjson. The pinned floor, 0.16.12, is
    langchain-core 1.9's own floor (review FR-07 corrected the reason).
    """
    floor = SpecifierSet(requirement_specs()["langsmith"])

    assert not floor.contains("0.16.10")
    assert floor.contains("0.16.12")


def test_no_requirement_carries_an_environment_marker():
    """
    A marker such as `; python_version < "3"` silently switches a pin off on
    the production platform while every floor test above still reads the
    version (a review mutant). The file uses no markers today; keep it so.
    """
    marked = [raw.strip() for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
              if ";" in raw.split("#", 1)[0]]

    assert marked == []


def test_the_test_dependencies_are_declared():
    """FR-12: this module imports yaml and packaging; neither may arrive only
    by accident through another package."""
    specs = requirement_specs()

    assert "pyyaml" in specs and "packaging" in specs


def test_application_code_never_imports_retired_packages():
    pattern = re.compile(r"^\s*(?:import|from)\s+(PyPDF2|orjson|langchain|langgraph)(?:[\s.,]|$)", re.M)
    hits = []
    for path in backend_sources():
        for match in pattern.finditer(path.read_text(encoding="utf-8", errors="replace")):
            hits.append(f"{path.relative_to(REPO)}: {match.group(0).strip()}")

    assert hits == []
