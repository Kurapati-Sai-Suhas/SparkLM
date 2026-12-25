"""
Dependency-audit gate for CI (QP-G96, GR-208 / GR-217 / GR-218).

Why this exists
---------------
CI used to run ``pip-audit --strict`` with ``--ignore-vuln`` flags written
straight into ci.yml, each carrying an ``EXPIRES:`` date in a comment and
the rule "Do not silently extend". Nothing enforced the date. Both
exceptions expired on 2026-10-01 and stayed in force for almost three
months, until the QP-G96 release audit found them.

This gate turns those dates into checks. Everything lives in one reviewed
file, ``backend/pip-audit-exceptions.json``:

``exceptions``  advisories the audit may ignore. Each needs an advisory id,
                the package, a reason long enough to be a justification,
                a ``premise``, an ``added`` date that is not in the future,
                an ``expires`` date that has not passed, at most
                ``MAX_WINDOW_DAYS`` between them, and what to do on expiry.
                ``premise`` is ``no-fixed-release`` (the exception exists
                because no fix is published) or ``fix-deferred`` (a fix
                exists and the upgrade is scheduled). A ``no-fixed-release``
                exception stops being valid the day a fix is published.
``sunsets``     packages that may stay in the resolved dependency set only
                until a date (for example a temporary fork with a fixed
                end of maintenance). After that date the gate fails while
                the package is still resolved.

How it decides
--------------
1. Validate the file. If anything is wrong the decision audit does not
   run and the gate exits 2. For the log, it still lists what the audit
   finds, with no ignores applied.
2. **Decision:** ``pip-audit --strict --requirement backend/requirements.txt``
   with exactly the listed ``--ignore-vuln`` ids. pip-audit decides; its
   failure status is returned unchanged.
3. **Inspection** (only after a clean decision): the same requirements,
   no ignores, ``--strict``, JSON with aliases. It checks what the file
   claims, and fails closed when it cannot:

   - exit 4 when the output is unreadable or proves nothing (no JSON,
     which is what ``--strict`` produces when a dependency cannot be
     audited; an empty dependency list; a dependency without a version;
     an advisory without ``id``, ``fix_versions`` or ``aliases``), and
     when an exception's advisory is not reported for its package at all.
     Either it no longer applies and the entry must go, or the output is
     incomplete; the gate cannot tell which;
   - exit 5 when an exception's premise is false: a ``no-fixed-release``
     advisory now lists a fixed release, or a ``fix-deferred`` one lists
     none;
   - exit 3 when a sunset has passed and the package is still resolved.

   It warns 30 days before a sunset and 14 days before an exception
   expires. (Review round 2, N-01: the inspection used to accept output
   that proved nothing, such as a skipped package, an empty list or a
   renamed key, so these checks could pass without checking anything.)

There is deliberately no option to override "today": CI must judge dates
against the real date. Tests call the functions directly with a fixed date.

Exit codes: 0 pass; 2 exceptions file refused (pip-audit's own usage
errors also exit 2; the log says which); 3 sunset passed; 4 inspection
unreadable or incomplete; 5 an exception's premise is false; anything
else is pip-audit's own status.

Standard library only. ``pip-audit`` must be installed in the running
interpreter. CI installs exactly ``PIP_AUDIT_VERSION``, the release whose
JSON layout the inspection checks.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_EXCEPTIONS = REPO / "backend" / "pip-audit-exceptions.json"
#: The file Render installs (render.yaml: rootDir backend, `pip install -r
#: requirements.txt`). A test ties the two together.
DEFAULT_REQUIREMENTS = REPO / "backend" / "requirements.txt"

#: The pip-audit release both workflows install (a test ties their pins to
#: this value). parse_inspection() accepts only the JSON layout it writes;
#: a different layout fails closed instead of passing silently.
PIP_AUDIT_VERSION = "2.10.1"

#: Longest an exception may run between review and expiry.
MAX_WINDOW_DAYS = 120
#: A reason shorter than this is a placeholder, not a justification.
MIN_REASON_CHARS = 40
#: Days before an exception expires at which the gate starts warning.
WARN_DAYS = 14
#: Days before a sunset at which the gate starts warning.
SUNSET_WARN_DAYS = 30
#: 'added' may be this many days ahead of the UTC date: an entry committed
#: in India before 05:30 IST is dated one day ahead of UTC.
CLOCK_SLACK_DAYS = 1

PREMISES = ("no-fixed-release", "fix-deferred")
EXCEPTION_FIELDS = ("id", "package", "premise", "reason", "added", "expires", "on_expiry")
SUNSET_FIELDS = ("package", "reason", "added", "sunset", "on_sunset")
ID_PATTERN = re.compile(r"[A-Z][A-Z0-9]*-[A-Za-z0-9][A-Za-z0-9._:-]*")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
PACKAGE_PATTERN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")

EXIT_REFUSED, EXIT_SUNSET, EXIT_INSPECTION, EXIT_FALSE_PREMISE = 2, 3, 4, 5


class GateError(Exception):
    """The exceptions file is not acceptable; the decision audit must not run."""


class InspectionError(Exception):
    """The JSON inspection is unreadable or incomplete; nothing it guards is verified."""


# ── reading and validating the file ─────────────────────────────────────

def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise GateError(f"duplicate key {key!r}: a reviewer could be shown a different list "
                            f"from the one the gate reads")
        out[key] = value
    return out


def load_exceptions(path: Path) -> dict:
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")  # tolerate a UTF-8 BOM
    except FileNotFoundError as exc:
        raise GateError(f"exceptions file not found: {path}") from exc
    except UnicodeDecodeError as exc:
        raise GateError("exceptions file is not UTF-8 text") from exc
    try:
        data = json.loads(raw, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise GateError(f"exceptions file is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise GateError("exceptions file must be a JSON object")
    return data


def _date(value, label, problems):
    if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
        problems.append(f"{label}: {value!r} is not a YYYY-MM-DD date")
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        problems.append(f"{label}: {value!r} is not a real calendar date")
        return None


def _missing(entry, fields):
    return [f for f in fields if not isinstance(entry.get(f), str) or not entry.get(f).strip()]


def _check_added(added, today, where, problems):
    if added is not None and added > today + dt.timedelta(days=CLOCK_SLACK_DAYS):
        problems.append(f"{where}: added {added} is in the future")


def _exception_problems(entries, today) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"exceptions[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be an object")
            continue
        vid = entry.get("id")
        if isinstance(vid, str) and vid:
            where = f"{where} ({vid!r})"
        missing = _missing(entry, EXCEPTION_FIELDS)
        if missing:
            problems.append(f"{where}: missing or empty field(s): {', '.join(missing)}")
            continue
        if not ID_PATTERN.fullmatch(vid):
            problems.append(f"{where}: id {vid!r} does not look like an advisory id")
        if vid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(vid)
        if not PACKAGE_PATTERN.fullmatch(entry["package"]):
            problems.append(f"{where}: package {entry['package']!r} is not a package name")
        if entry["premise"] not in PREMISES:
            problems.append(f"{where}: premise must be one of {', '.join(PREMISES)}")
        if len(entry["reason"].strip()) < MIN_REASON_CHARS:
            problems.append(
                f"{where}: reason is shorter than {MIN_REASON_CHARS} characters; "
                f"say why the advisory does not apply or cannot be fixed yet"
            )
        added = _date(entry["added"], f"{where} added", problems)
        expires = _date(entry["expires"], f"{where} expires", problems)
        if added is None or expires is None:
            continue
        _check_added(added, today, where, problems)
        if expires < added:
            problems.append(f"{where}: expires {expires} is before added {added}")
        elif (expires - added).days > MAX_WINDOW_DAYS:
            problems.append(
                f"{where}: window {added} -> {expires} is {(expires - added).days} days; "
                f"the maximum is {MAX_WINDOW_DAYS}. Renew it in a reviewed commit instead."
            )
        if expires < today:
            problems.append(
                f"{where}: EXPIRED on {expires}. Fix it ({entry['on_expiry'].strip()}) "
                f"or re-justify it in review; do not silently extend."
            )
    return problems


def _sunset_problems(entries, today) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"sunsets[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be an object")
            continue
        if isinstance(entry.get("package"), str) and entry["package"]:
            where = f"{where} ({entry['package']!r})"
        missing = _missing(entry, SUNSET_FIELDS)
        if missing:
            problems.append(f"{where}: missing or empty field(s): {', '.join(missing)}")
            continue
        if not PACKAGE_PATTERN.fullmatch(entry["package"]):
            problems.append(f"{where}: package {entry['package']!r} is not a package name")
        key = normalize(entry["package"])
        if key in seen:
            problems.append(f"{where}: duplicate package")
        seen.add(key)
        if len(entry["reason"].strip()) < MIN_REASON_CHARS:
            problems.append(f"{where}: reason is shorter than {MIN_REASON_CHARS} characters")
        added = _date(entry["added"], f"{where} added", problems)
        sunset = _date(entry["sunset"], f"{where} sunset", problems)
        if added is None or sunset is None:
            continue
        _check_added(added, today, where, problems)
        if sunset < added:
            problems.append(f"{where}: sunset {sunset} is before added {added}")
    return problems


def validate(data: dict, today: dt.date) -> list[dict]:
    """The active exceptions, or GateError listing every problem in the file."""
    return validate_file(data, today)[0]


def validate_file(data: dict, today: dt.date) -> tuple[list[dict], list[dict]]:
    """
    (exceptions, sunsets), or GateError listing every problem in the file.

    All problems are collected before raising so one CI run shows the whole
    list instead of one complaint per push. An unknown top-level key is a
    problem too: a misspelt "sunsets" must not silently disable sunsets.
    """
    problems: list[str] = []
    unknown = sorted(set(data) - {"_about", "exceptions", "sunsets"})
    if unknown:
        problems.append(f"unknown top-level key(s): {', '.join(unknown)}")
    exceptions = data.get("exceptions")
    if not isinstance(exceptions, list):
        problems.append('"exceptions" must be a list (it may be empty)')
        exceptions = []
    sunsets = data.get("sunsets", [])
    if not isinstance(sunsets, list):
        problems.append('"sunsets" must be a list (it may be empty or absent)')
        sunsets = []
    problems += _exception_problems(exceptions, today)
    problems += _sunset_problems(sunsets, today)
    if problems:
        raise GateError("\n".join(problems))
    return exceptions, sunsets


# ── the decision audit and the inspection ───────────────────────────────

def build_command(requirements: Path, entries: list[dict]) -> list[str]:
    command = [sys.executable, "-m", "pip_audit", "--strict", "--requirement", str(requirements)]
    for entry in entries:
        command += ["--ignore-vuln", entry["id"]]
    return command


def build_inspection_command(requirements: Path) -> list[str]:
    # --strict: a dependency pip-audit cannot audit aborts the run before any
    # JSON is written, so it cannot pass as "not resolved" (review N-01).
    # --aliases on: an exception keyed by a CVE must still match an advisory
    # filed under its GHSA or PYSEC id. JSON's "auto" turns aliases on today;
    # that is a default, not a contract.
    return [sys.executable, "-m", "pip_audit", "--strict", "--requirement", str(requirements),
            "--format", "json", "--aliases", "on", "--progress-spinner", "off"]


def normalize(name: str) -> str:
    """PEP 503 project-name normalisation."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def parse_inspection(data) -> list[dict]:
    """
    The dependency list from pip-audit's JSON, or InspectionError.

    Only output that can prove something is accepted (review round 2,
    N-01): a non-empty list in which every dependency was audited (it has a
    version and a ``vulns`` list) and every advisory has an ``id`` and
    ``fix_versions`` and ``aliases`` lists. A skipped package, an empty
    list or a renamed key used to read as "absent" or "no advisories", so
    the premise and sunset checks passed without checking anything.
    """
    deps = data.get("dependencies") if isinstance(data, dict) else None
    if not isinstance(deps, list) or not deps:
        raise InspectionError("pip-audit JSON has no usable dependency list")
    for index, item in enumerate(deps):
        name = item.get("name") if isinstance(item, dict) else None
        if not _text(name):
            raise InspectionError(f"pip-audit JSON dependency #{index} has no name")
        if "skip_reason" in item or not _text(item.get("version")):
            reason = item.get("skip_reason") or "no version reported"
            raise InspectionError(f"pip-audit did not audit {name} ({reason})")
        vulns = item.get("vulns")
        if not isinstance(vulns, list):
            raise InspectionError(f"pip-audit JSON has no 'vulns' list for {name}")
        for vuln in vulns:
            if not (isinstance(vuln, dict) and _text(vuln.get("id"))
                    and _strings(vuln.get("fix_versions")) and _strings(vuln.get("aliases"))):
                raise InspectionError(
                    f"pip-audit JSON has an advisory for {name} without an id, "
                    f"fix_versions or aliases")
    return deps


def inspect(requirements: Path) -> list[dict]:
    """The resolved dependencies with every advisory pip-audit knows (no ignores)."""
    proc = subprocess.run(build_inspection_command(requirements), capture_output=True,
                          text=True, encoding="utf-8")
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        tail = (proc.stderr or "").strip()[-400:]
        raise InspectionError(f"pip-audit JSON could not be read (exit {proc.returncode}): {tail}") from exc
    return parse_inspection(data)


def _vulns(deps):
    for dep in deps:
        for vuln in dep["vulns"]:
            yield dep, vuln, {vuln["id"], *vuln["aliases"]}


def check_exceptions(deps: list[dict], exceptions: list[dict]) -> tuple[list[str], list[str]]:
    """
    (unverified, false_premises) for the active exceptions.

    unverified: the advisory is not reported for the listed package at all.
    Either it no longer applies, and the entry must be removed in a reviewed
    commit, or the output is incomplete. The gate cannot tell which, so it
    fails closed (review N-01: a missing advisory used to pass silently).

    false_premises: a ``no-fixed-release`` advisory now lists a fixed
    release, or a ``fix-deferred`` one lists none.
    """
    by_package: dict[str, list[dict]] = {}
    for dep in deps:
        by_package.setdefault(normalize(dep["name"]), []).append(dep)
    unverified, false_premises = [], []
    for entry in exceptions:
        vid, package = entry["id"], entry["package"]
        found = [(dep, vuln) for dep in by_package.get(normalize(package), [])
                 for vuln in dep["vulns"] if vid == vuln["id"] or vid in vuln["aliases"]]
        if not found:
            unverified.append(
                f"exception {vid} ({package}): pip-audit does not report this advisory for "
                f"{package}. If it no longer applies, remove the exception in a reviewed "
                f"commit; otherwise the audit output is incomplete.")
            continue
        dep = found[0][0]
        fixes = sorted({fix for _, vuln in found for fix in vuln["fix_versions"]})
        if entry["premise"] == "no-fixed-release" and fixes:
            false_premises.append(
                f"exception {vid} ({dep['name']} {dep['version']}) says no fixed release "
                f"exists, but pip-audit now lists {', '.join(fixes)}. Upgrade "
                f"{dep['name']} and remove the exception.")
        elif entry["premise"] == "fix-deferred" and not fixes:
            false_premises.append(
                f"exception {vid} ({dep['name']} {dep['version']}) says a fix exists and the "
                f"upgrade is deferred, but pip-audit lists no fixed release. Correct the "
                f"premise to no-fixed-release in a reviewed commit.")
    return unverified, false_premises


def sunset_status(deps: list[dict], sunsets: list[dict], today: dt.date) -> tuple[list[str], list[str]]:
    """(failures, warnings) for sunset packages still in the resolved set."""
    present = {normalize(d["name"]): d["version"] for d in deps}
    failures, warnings = [], []
    for entry in sunsets:
        key = normalize(entry["package"])
        if key not in present:
            continue
        version = present[key]
        sunset = dt.date.fromisoformat(entry["sunset"])
        left = (sunset - today).days
        if left < 0:
            failures.append(f"{entry['package']} {version} is past its sunset ({sunset}): "
                            f"{entry['on_sunset'].strip()}")
        elif left <= SUNSET_WARN_DAYS:
            warnings.append(f"{entry['package']} {version} reaches its sunset on {sunset} "
                            f"({left} days): {entry['on_sunset'].strip()}")
    return failures, warnings


def show_findings_for_refusal(requirements: Path, data: dict) -> None:
    """FR-11: a refused file must not hide the audit's findings from the log."""
    listed = set()
    for entry in data.get("exceptions") or []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            listed.add(entry["id"])
    try:
        deps = inspect(requirements)
    except InspectionError as exc:
        print(f"(could not list the audit's findings: {exc})", file=sys.stderr)
        return
    rows = []
    for dep, vuln, ids in _vulns(deps):
        mark = "listed in the refused file" if ids & listed else "NOT excepted"
        fixes = ", ".join(vuln["fix_versions"]) or "no fix listed"
        rows.append(f"  {dep['name']} {dep['version']}  {vuln['id']}  ({fixes})  [{mark}]")
    print("What the audit reports with no ignores applied (for information; the gate "
          "still fails):", file=sys.stderr)
    print("\n".join(rows) if rows else "  no known vulnerabilities", file=sys.stderr)


# ── entry point ─────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--exceptions", type=Path, default=DEFAULT_EXCEPTIONS)
    parser.add_argument("--requirements", type=Path, default=DEFAULT_REQUIREMENTS)
    parser.add_argument(
        "--check-only", action="store_true",
        help="validate the exceptions file and stop (no network, no audit)",
    )
    args = parser.parse_args(argv)

    today = dt.datetime.now(dt.timezone.utc).date()
    data: dict = {}
    try:
        data = load_exceptions(args.exceptions)
        exceptions, sunsets = validate_file(data, today)
    except GateError as exc:
        print(f"pip-audit exceptions REFUSED (decision audit not run):\n{exc}", file=sys.stderr)
        if not args.check_only:
            show_findings_for_refusal(args.requirements, data)
        return EXIT_REFUSED

    print(f"pip-audit exceptions accepted ({len(exceptions)} active, {len(sunsets)} sunset(s), "
          f"checked {today}):")
    for entry in exceptions:
        left = (dt.date.fromisoformat(entry["expires"]) - today).days
        print(f"  {entry['id']}  {entry['package']}  [{entry['premise']}]  expires "
              f"{entry['expires']} ({left} days left)")
        if left <= WARN_DAYS:
            print(f"::warning::pip-audit exception {entry['id']} ({entry['package']}) "
                  f"expires {entry['expires']}; fix or re-justify it now.")
    for entry in sunsets:
        left = (dt.date.fromisoformat(entry["sunset"]) - today).days
        print(f"  sunset {entry['package']}  {entry['sunset']} ({left} days left)")
    if args.check_only:
        return 0

    command = build_command(args.requirements, exceptions)
    print("decision audit:", " ".join(command[1:]), flush=True)
    status = subprocess.call(command)
    if status != 0:
        return status

    print("inspection: the same requirements, no ignores, --strict, JSON with aliases", flush=True)
    try:
        deps = inspect(args.requirements)
    except InspectionError as exc:
        print(f"::error::{exc}. Sunsets and exception premises are unverified, so the gate fails.")
        return EXIT_INSPECTION
    print(f"  {len(deps)} dependencies resolved")
    unverified, false_premises = check_exceptions(deps, exceptions)
    failures, warnings = sunset_status(deps, sunsets, today)
    for message in warnings:
        print(f"::warning::{message}")
    for message in unverified + false_premises + failures:
        print(f"::error::{message}")
    if unverified:
        return EXIT_INSPECTION
    if false_premises:
        return EXIT_FALSE_PREMISE
    if failures:
        return EXIT_SUNSET
    print(f"  every exception verified ({len(exceptions)}); sunsets checked ({len(sunsets)})")
    print("dependency audit gate: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
