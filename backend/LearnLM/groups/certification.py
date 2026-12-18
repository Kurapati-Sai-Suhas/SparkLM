"""
Per-language certification of a canonical QuestionVersion (QP-G90 Phase 5,
S5) and the canonical Oracle it gates (T6).

Certification is EVIDENCE, not approval. `certify` runs the cert-policy-1
probes through `canonical_grading` with an injected runner, writes one
`CertificationEvidence` row per probe (detail.run_id = the header's run_id)
and one `LanguageCertification` header, in ONE transaction under advisory
lock (47032, version). The header's verdict is DERIVED by
`trust_derivation.language_certification` from the rows just built.

cert-policy-1 (owner default D2): per case ROUND_TRIP; STARTER_COMPILE;
NEGATIVE_PROBE (the stub must fail at least one case, else the suite is
vacuous in that language); LANGUAGE_REFERENCE (REFERENCE_PARITY) on every
case with an approved, active reference in that language.

Runners. `LocalRunner` executes on this machine's toolchains with the
Judge0 profile's dialect flags. It is ADAPTER evidence recorded against a
labelled stand-in RuntimeIdentity (provider `local-standin`, assurance
UNKNOWN, policy_match False) and is refused on any database that is not a
test database (owner default D3): it can make certification CERTIFIED and
never makes a question eligible. The Judge0 runner is S12 and is refused
here until capacity and the `learnlm_certify_rw` role exist.
"""

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid

from django.db import connections, transaction
from django.utils import timezone

from groups import canonical_grading as grading
from groups import judge0_certification
from groups import question_versions
from groups import trust_derivation as td
from groups.canonical import bindings
from groups.canonical import kinds as k
from groups.canonical import types as t
from groups.canonical.kinds import CANONICAL_WIRE_CONTRACT

POLICY_VERSION = "cert-policy-1"
STANDIN_PROVIDER = "local-standin"
_LOCK_NAMESPACE = 47032


class CertificationRefused(Exception):
    """A precondition failed; nothing was written."""


# ═══════════════════════════════════════════════════════════════════════
# Where local execution is allowed (D3)
# ═══════════════════════════════════════════════════════════════════════

def _database_name(alias):
    return str(connections[alias].settings_dict.get("NAME") or "")


def local_runner_problems(alias):
    name = _database_name(alias)
    if not name.startswith("test_"):
        return [f"the local stand-in runner runs only on a test database "
                f"(owner decision D3); {alias!r} is {name!r}. Local "
                f"execution is adapter evidence, never certification on "
                f"the grading runtime."]
    return []


# ═══════════════════════════════════════════════════════════════════════
# The local stand-in runner
# ═══════════════════════════════════════════════════════════════════════

def _run(cmd, **kwargs):
    return subprocess.run(cmd, capture_output=True, **kwargs)


class LocalRunner:
    """`runner(source, language, stdin)` on local toolchains, Judge0-shaped."""

    def __init__(self, timeout=30):
        self.timeout = timeout
        self.workdir = tempfile.mkdtemp(prefix="sparklm_p5_")
        self._built = {}

    def _build(self, source, language):
        key = (language, hashlib.sha256(source.encode()).hexdigest())
        if key in self._built:
            return self._built[key]
        folder = tempfile.mkdtemp(dir=self.workdir)

        def write(name):
            path = os.path.join(folder, name)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(source)
            return path

        result = None
        if language == "python":
            try:
                ast.parse(source, feature_version=(3, 11))
            except SyntaxError as exc:
                result = (None, f"python 3.11 syntax: {exc}", "runtime")
            else:
                result = ([sys.executable, "-I", "-B", write("main.py")],
                          "", "")
        elif language == "javascript":
            from groups.canonical.bindings import profiles

            bad = [tok for tok in profiles.NODE12_FORBIDDEN if tok in source]
            result = ((None, f"node 12 forbids {bad}", "runtime") if bad
                      else (["node", write("main.js")], "", ""))
        elif language == "java":
            write("Main.java")
            done = _run(["javac", "--release", "13", "-encoding", "UTF-8",
                         "Main.java"], cwd=folder, text=True,
                        timeout=self.timeout * 4)
            result = ((None, done.stderr[:2000], "compile") if done.returncode
                      else (["java", "-cp", folder, "Main"], "", ""))
        elif language in ("c", "cpp"):
            name = "main.c" if language == "c" else "main.cpp"
            write(name)
            exe = os.path.join(folder, "main.exe")
            compiler = (["gcc", "-std=gnu11"] if language == "c"
                        else ["g++", "-std=gnu++14"])
            done = _run(compiler + [name, "-o", exe], cwd=folder, text=True,
                        timeout=self.timeout * 4)
            result = ((None, done.stderr[:2000], "compile") if done.returncode
                      else ([exe], "", ""))
        else:
            result = (None, f"no local toolchain for {language}", "compile")
        self._built[key] = result
        return result

    def __call__(self, source, language, stdin=""):
        try:
            command, problem, stage = self._build(source, language)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"error": f"local toolchain unavailable: {exc}"}
        if command is None:
            if stage == "compile":
                return {"status_id": 6, "status": "Compilation Error",
                        "stdout": "", "stderr": "",
                        "compile_output": problem}
            return {"status_id": 11, "status": "Runtime Error (NZEC)",
                    "stdout": "", "stderr": problem, "compile_output": ""}
        try:
            done = _run(command, input=stdin.encode("utf-8"),
                        timeout=self.timeout)
        except subprocess.TimeoutExpired:
            return {"status_id": 5, "status": "Time Limit Exceeded",
                    "stdout": "", "stderr": "", "compile_output": ""}
        except OSError as exc:
            return {"error": f"local toolchain unavailable: {exc}"}
        stdout = done.stdout.decode("utf-8", "replace")
        stderr = done.stderr.decode("utf-8", "replace")[:2000]
        if done.returncode != 0:
            return {"status_id": 11, "status": "Runtime Error (NZEC)",
                    "stdout": stdout, "stderr": stderr, "compile_output": "",
                    "exit_code": done.returncode}
        return {"status_id": 3, "status": "Accepted", "stdout": stdout,
                "stderr": stderr, "compile_output": ""}


_TOOL_VERSION = {
    "python": lambda: f"CPython {sys.version.split()[0]} (local; Judge0 "
                      f"profile 3.11.2)",
    "javascript": lambda: "Node " + _first_line(["node", "--version"])
                          + " (local; Judge0 profile 12.14)",
    "java": lambda: _first_line(["javac", "-version"])
                    + " --release 13 (local; Judge0 profile OpenJDK 13)",
    "c": lambda: _first_line(["gcc", "--version"])
                 + " -std=gnu11 (local; Judge0 profile GCC 9.2)",
    "cpp": lambda: _first_line(["g++", "--version"])
                   + " -std=gnu++14 (local; Judge0 profile G++ 9.2)",
}


def _first_line(cmd):
    try:
        done = _run(cmd, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    text = (done.stdout or done.stderr or "").strip().splitlines()
    return text[0][:60] if text else "unknown"


def standin_identity(language, using="default"):
    """The labelled stand-in RuntimeIdentity for `language` (+ observation)."""
    from common import languages
    from groups.models import RuntimeIdentity, RuntimeObservation

    lang = languages.get(language)
    fields = {
        "schema_version": 1, "provider": STANDIN_PROVIDER,
        "provider_host": "localhost", "provider_version": "local",
        "language_key": language,
        "language_id": lang.judge0_id if lang else 0,
        "runtime_name": _TOOL_VERSION[language]()[:100],
        "expected_runtime": "", "policy_match": False,
        "compile_cmd": "", "run_cmd": "", "compiler_options": "",
        "limits": {}, "config_digest": "", "image_digest": "",
        "assurance": RuntimeIdentity.ASSURANCE_UNKNOWN,
    }
    digest = hashlib.sha256(json.dumps(
        fields, sort_keys=True).encode()).hexdigest()
    identity, _ = RuntimeIdentity.objects.using(using).get_or_create(
        identity_digest=digest, defaults=fields)
    if not RuntimeObservation.objects.using(using).filter(
            identity=identity).exists():
        RuntimeObservation.objects.using(using).create(
            identity=identity,
            source=RuntimeObservation.SOURCE_METADATA_PROBE,
            detail={"standin": True, "note": "LOCAL STAND-IN: adapter "
                                             "evidence, not Judge0"})
    return identity


def is_standin(identity):
    return identity is not None and identity.provider == STANDIN_PROVIDER


def runner_pairing_problems(runner, runtime_identity, using):
    """
    Enforced in the LIBRARY, not only in `certify_language` (QP-G90 review
    D-05): local execution is recorded only against the labelled stand-in
    identity, and stand-in evidence only on a test database (D3). Otherwise
    a local run could be written as evidence about the Judge0 runtime.
    """
    problems = []
    if isinstance(runner, LocalRunner) and not is_standin(runtime_identity):
        problems.append(
            f"the local runner may record only against the labelled "
            f"stand-in runtime ({STANDIN_PROVIDER}), not "
            f"{getattr(runtime_identity, 'provider', None)!r}: local "
            f"execution is never evidence about the grading runtime")
    if is_standin(runtime_identity) or isinstance(runner, LocalRunner):
        problems += local_runner_problems(using)
    # QP-G91 (Agent B, S12): a Judge0 runner pairs only with the exact
    # configured Judge0 identity, and a Judge0 identity is recorded only by
    # the Judge0 certification runner.
    problems += judge0_certification.judge0_pairing_problems(
        runner, runtime_identity)
    return problems


# ═══════════════════════════════════════════════════════════════════════
# What a certification binds
# ═══════════════════════════════════════════════════════════════════════

def sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def binding_problems(version, spec, language, using):
    supported, reasons = spec.language_support()[language]
    if not supported:
        return [f"{language} is UNSUPPORTED for this spec: {reasons}"]
    starter = question_versions.version_artifact(version, "starter",
                                                 language, using)
    harness = question_versions.version_artifact(version, "harness",
                                                 language, using)
    if starter is None or harness is None:
        return [f"version {version.pk} records no {language} binding"]
    try:
        fresh_starter, fresh_harness = bindings.generate(spec.kind, language)
    except bindings.LanguageUnsupported as exc:
        return [str(exc)]
    if (fresh_starter, fresh_harness) != (starter, harness):
        return [f"the {language} generator changed since version "
                f"{version.pk} was recorded; re-record the version "
                f"(a LANGUAGE_BINDING change) and re-certify"]
    return []


def current_digests(version, spec, language, using):
    return {
        "graded_spec_digest": spec.graded_digest(),
        "suite_digest": spec.suite_digest(),
        "wire_contract": CANONICAL_WIRE_CONTRACT,
        "starter_digest": sha(question_versions.version_artifact(
            version, "starter", language, using)),
        "harness_digest": sha(question_versions.version_artifact(
            version, "harness", language, using)),
        "generator_digest": bindings.generator_digest(language),
        "grader_digest": grading.grader_digest(),
    }


def reference_for(question_id, language, using):
    from groups.models import ReferenceSolution

    return (ReferenceSolution.objects.using(using)
            .filter(question_id=question_id, language=language,
                    is_active=True,
                    review_state=ReferenceSolution.REVIEW_APPROVED)
            .order_by("-pk").first())


def reference_matches(header, reference):
    """
    True when `header` measured exactly `reference` — the same row and the
    same source — so its REFERENCE_PARITY still describes the reference in
    force. Part of the content address (QP-G90 review D-01).
    """
    return (reference is not None
            and header.reference_id == reference.pk
            and bool(header.reference_source_hash)
            and header.reference_source_hash == (reference.source_hash or ""))


# ═══════════════════════════════════════════════════════════════════════
# Probes
# ═══════════════════════════════════════════════════════════════════════

def _roundtrip(spec, case, language, runner):
    """(outcome, detail): the binding's codec carries this case's values."""
    if not isinstance(spec.kind, (k.FunctionKind,)):
        return "BLOCKED", f"round trip for {spec.kind.kind} is not in slice"
    types = bindings.types_used(spec.kind)
    index = {ctype.dsl(): i for i, ctype in enumerate(types)}
    named, expected = spec.decoded_case(case)
    values = [(p.ctype, named[p.name]) for p in spec.kind.signature.params]
    values.append((spec.kind.signature.returns, expected))
    stdin = " ".join(f"{index[ctype.dsl()]} {ctype.encode(value)}"
                     for ctype, value in values) + "\n"
    driver = bindings.roundtrip_driver(types, language)
    verdict = runner(driver, language, stdin)
    from groups import execution_status
    status = execution_status.classify_judge0(verdict)
    if not status.attributable:
        return "BLOCKED", f"provider: {status.outcome}"
    if status.outcome != execution_status.ACCEPTED:
        return "FAIL", f"driver {status.outcome}: {status.detail}"[:200]
    reader = t.TokenReader(str(verdict.get("stdout") or ""))
    for ctype, value in values:
        try:
            got_index = reader.count()
            got = types[got_index].read(reader)
        except Exception as exc:                             # noqa: BLE001
            return "FAIL", f"undecodable echo: {exc}"[:200]
        if got_index != index[ctype.dsl()] or not ctype.same(got, value):
            return "FAIL", f"{ctype.dsl()} did not survive the round trip"
    return "PASS", ""


def run_probes(version, spec, language, runner, reference, using):
    """[evidence dicts] for cert-policy-1, and blockers."""
    harness = question_versions.version_artifact(version, "harness",
                                                 language, using)
    starter = question_versions.version_artifact(version, "starter",
                                                 language, using)
    rows, blockers = [], []
    for case in spec.cases:
        outcome, detail = _roundtrip(spec, case, language, runner)
        rows.append({"probe": "ROUND_TRIP", "case_id": case.id,
                     "outcome": outcome, "detail": detail})

    stub = [grading.run_case(spec, case, harness, language, starter, runner)
            for case in spec.cases]
    first = stub[0] if stub else None
    compiled = first is not None and first.attributable and \
        first.outcome in (grading.ACCEPTED, grading.WRONG_ANSWER)
    rows.append({"probe": "STARTER_COMPILE", "case_id": "",
                 "outcome": "PASS" if compiled else (
                     "BLOCKED" if first is not None and not first.attributable
                     else "FAIL"),
                 "detail": "" if compiled else (first.detail if first
                                                else "no cases")[:200]})
    wrong = [r for r in stub if r.outcome != grading.ACCEPTED
             and r.attributable]
    # QP-G91 (Agent B, P2): a provider fault is never negative evidence.
    # When no attributable stub run shows a wrong answer and some stub run
    # was not attributable, the probe is BLOCKED (unmeasured), not a
    # "vacuous suite" FAIL.
    unmeasured = [r for r in stub if not r.attributable]
    vacuous = not wrong and not unmeasured
    rows.append({"probe": "NEGATIVE_PROBE", "case_id": "",
                 "outcome": "PASS" if wrong else (
                     "BLOCKED" if unmeasured else "FAIL"),
                 "detail": (f"the stub fails {len(wrong)} case(s)" if wrong
                            else "the provider did not execute the stub"
                            if unmeasured else
                            f"vacuous suite in {language}: the stub passes "
                            f"every case")})
    if vacuous:
        blockers.append(f"vacuous suite in {language}: the generated stub "
                        f"passes every case (NEGATIVE_PROBE)")

    if reference is None:
        blockers.append(f"REFERENCE_PARITY: no approved, active {language} "
                        f"reference (cert-policy-1 requires one per "
                        f"certified language, D2)")
        rows.append({"probe": "LANGUAGE_REFERENCE", "case_id": "",
                     "outcome": "BLOCKED",
                     "detail": "no reference in this language"})
    else:
        for case in spec.cases:
            result = grading.run_case(spec, case, harness, language,
                                      reference.source_code, runner)
            rows.append({
                "probe": "LANGUAGE_REFERENCE", "case_id": case.id,
                "outcome": ("PASS" if result.outcome == grading.ACCEPTED
                            else "BLOCKED" if not result.attributable
                            else "FAIL"),
                "detail": "" if result.outcome == grading.ACCEPTED
                else f"{result.outcome}: {result.detail}"[:200]})
    for row in rows:
        if row["outcome"] == "FAIL" and row["probe"] != "NEGATIVE_PROBE":
            blockers.append(f"{row['probe']} failed"
                            + (f" for case {row['case_id']}"
                               if row["case_id"] else "")
                            + (f": {row['detail']}" if row["detail"] else ""))
        elif row["outcome"] == "BLOCKED" and row["probe"] != \
                "LANGUAGE_REFERENCE":
            blockers.append(f"{row['probe']} could not be measured: "
                            f"{row['detail']}")
    return rows, blockers


def evidence_digest(rows):
    material = sorted((r["probe"], r["case_id"], r["outcome"]) for r in rows)
    return hashlib.sha256(json.dumps(material).encode()).hexdigest()


# ═══════════════════════════════════════════════════════════════════════
# certify
# ═══════════════════════════════════════════════════════════════════════

def certify(version, language, *, runner, runtime_identity, recorded_by,
            using="default", record=True):
    """
    (header or None, created, plan) for one certification run. Refuses
    (CertificationRefused) before executing anything when a precondition
    fails; `record=False` executes nothing and writes nothing.

    QP-G94 (GR-146): the three phases are also available separately —
    `prepare_certification` (validate, no execution, no write),
    `run_probes` (execution, NO transaction open) and
    `write_certification` (one short transaction) — so the Judge0 command
    can record its runtime identity and close its execution ledger in the
    same short transaction as the evidence.
    """
    prepared = prepare_certification(version, language, runner=runner,
                                     runtime_identity=runtime_identity,
                                     using=using)
    if prepared["reusable"] is not None:
        return prepared["reusable"], False, prepared["plan"]
    if not record:
        return None, False, prepared["plan"]
    rows, blockers = run_probes(version, prepared["spec"], language, runner,
                                prepared["reference"], using)
    header = write_certification(prepared, rows, blockers,
                                 runtime_identity=runtime_identity,
                                 recorded_by=recorded_by, using=using)
    return header, True, prepared["plan"]


def prepare_certification(version, language, *, runner, runtime_identity,
                          using="default"):
    """
    Every precondition of a certification run, checked BEFORE execution:
    {"spec", "digests", "reference", "plan", "reusable"}. `reusable` is an
    identical PASS header already recorded on a SAVED `runtime_identity`
    (content-addressed reuse), else None. `runtime_identity` may be an
    UNSAVED instance (the Judge0 command records its identity only with the
    evidence): its pairing is checked, reuse is not possible.
    """
    from groups.models import LanguageCertification

    spec, problem = question_versions.spec_for(version, using)
    if spec is None:
        raise CertificationRefused(
            problem or f"version {version.pk} is not canonical (a legacy "
                       f"snapshot is not certifiable)")
    problems = binding_problems(version, spec, language, using)
    if runtime_identity is None:
        problems.append("no runtime identity: adapter evidence with no "
                        "runtime certifies nothing")
    elif runtime_identity.language_key != language:
        problems.append(f"runtime identity {runtime_identity.pk} is for "
                        f"{runtime_identity.language_key}, not {language}")
    problems += runner_pairing_problems(runner, runtime_identity, using)
    if problems:
        raise CertificationRefused("; ".join(problems))

    digests = current_digests(version, spec, language, using)
    reference = reference_for(version.question_id, language, using)
    plan = {"version": version.pk, "language": language,
            "runtime_identity": runtime_identity.pk,
            "standin": is_standin(runtime_identity),
            "reference": reference.pk if reference else None, **digests}

    reusable = None
    if runtime_identity.pk is not None:
        latest = (LanguageCertification.objects.using(using)
                  .filter(version=version, language=language,
                          runtime_identity=runtime_identity,
                          verdict=LanguageCertification.VERDICT_PASS,
                          policy_version=POLICY_VERSION)
                  .order_by("-created_at", "-pk").first())
        # Reuse only what was measured against the reference that is
        # current now (QP-G90 review D-01): cert-policy-1 requires
        # REFERENCE_PARITY (D2), so a replaced reference, or none at all, is
        # a different certification.
        if latest is not None and reference is not None and all(
                getattr(latest, key) == value
                for key, value in digests.items()) \
                and reference_matches(latest, reference):
            reusable = latest
    return {"spec": spec, "digests": digests, "reference": reference,
            "plan": plan, "reusable": reusable, "version": version,
            "language": language}


def binding_changes(prepared, using="default"):
    """
    Why the certification prepared BEFORE execution no longer describes the
    version (GR-132 shape, re-derived at write time): a generator, grader,
    harness or the reference in force moved while the probes ran. [] when
    the measurement still describes it.
    """
    version, language = prepared["version"], prepared["language"]
    problems = []
    if current_digests(version, prepared["spec"], language,
                       using) != prepared["digests"]:
        problems.append("the binding (generator, grader, starter or "
                        "harness) changed while the probes ran")
    fresh = reference_for(version.question_id, language, using)
    before = prepared["reference"]
    if (fresh is None) != (before is None) or (
            fresh is not None and (fresh.pk != before.pk
                                   or fresh.source_hash !=
                                   before.source_hash)):
        problems.append("the reference in force changed while the probes "
                        "ran")
    return problems


def write_certification(prepared, rows, blockers, *, runtime_identity,
                        recorded_by, using="default", before_commit=None):
    """
    The header and its evidence rows, in ONE short transaction under the
    version's advisory lock (47032). `before_commit(header)`, if given, runs
    inside the same transaction (the Judge0 command closes its execution
    ledger there): it either commits with the evidence or not at all.
    """
    from groups.models import CertificationEvidence, LanguageCertification

    version, language = prepared["version"], prepared["language"]
    spec, digests = prepared["spec"], prepared["digests"]
    reference = prepared["reference"]
    run_id = uuid.uuid4()
    now = timezone.now()
    for row in rows:
        row.update(harness_digest=digests["harness_digest"],
                   generator_digest=digests["generator_digest"],
                   runtime_identity_id=runtime_identity.pk, created_at=now)
    verdict_state = td.language_certification(
        True, [], rows, [c.id for c in spec.cases],
        harness_digest=digests["harness_digest"],
        generator_digest=digests["generator_digest"],
        runtime_identity_id=runtime_identity.pk, risk_tier=None,
        require_reference=True)
    passed = verdict_state.state == td.CERTIFIED and not blockers
    if not passed and not blockers:
        blockers = list(verdict_state.reasons)

    with transaction.atomic(using=using):
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                           [_LOCK_NAMESPACE, version.pk])
        CertificationEvidence.objects.using(using).bulk_create([
            CertificationEvidence(
                version=version, language=language,
                runtime_identity=runtime_identity, probe=row["probe"],
                case_id=row["case_id"], outcome=row["outcome"],
                harness_digest=row["harness_digest"],
                generator_digest=row["generator_digest"],
                detail={"run_id": str(run_id), "detail": row["detail"],
                        "policy": POLICY_VERSION,
                        "grader_digest": digests["grader_digest"],
                        "standin": is_standin(runtime_identity)})
            for row in rows])
        counts = {}
        for row in rows:
            key = f"{row['probe']}:{row['outcome']}"
            counts[key] = counts.get(key, 0) + 1
        header = LanguageCertification(
            version=version, language=language,
            runtime_identity=runtime_identity, run_id=run_id,
            policy_version=POLICY_VERSION,
            comparator={**spec.comparator.to_json(),
                        "output_order": spec.output_order},
            reference=reference,
            reference_source_hash=(reference.source_hash or "")
            if reference else "",
            probe_counts=counts, evidence_digest=evidence_digest(rows),
            verdict=(LanguageCertification.VERDICT_PASS if passed
                     else LanguageCertification.VERDICT_FAIL),
            blockers=blockers, recorded_by_id=recorded_by.pk, **digests)
        header.full_clean()
        header.save(using=using)
        if before_commit is not None:
            before_commit(header)
    return header


# ═══════════════════════════════════════════════════════════════════════
# The canonical Oracle (T6): only through a binding certified BEFORE it ran
# (QP-G91, S8: the official `oracle_execute --version` branch runs this)
# ═══════════════════════════════════════════════════════════════════════

#: Runs per case. Two is the minimum that can detect disagreement at all,
#: as for the legacy Oracle (`oracle_pipeline.REQUIRED_RUNS`); canonical
#: correctness counts at least two runs per source (trust_derivation).
ORACLE_REQUIRED_RUNS = 2

CASE_OK = "OK"
CASE_UNAVAILABLE = "UNAVAILABLE"
CASE_EXECUTION_FAILED = "EXECUTION_FAILED"
CASE_NONDETERMINISTIC = "NONDETERMINISTIC"
RECON_AGREEMENT = "AGREEMENT"
RECON_CONFLICT = "CONFLICT"


def rejudge(spec, case, payload):
    """
    The canonical outcome of a RECORDED result payload: the same
    `canonical_grading.judge` the run was judged by, fed the payload framed
    exactly as a harness writes it. Lets the artifact re-derive agreement
    from immutable OracleExecution columns instead of trusting `executor`.
    """
    verdict = {"status_id": 3, "status": "Accepted",
               "stdout": f"{k.RESULT_MARKER}\n{payload or ''}\n",
               "stderr": "", "compile_output": ""}
    return grading.judge(spec, case, verdict).outcome


def existing_standin_identity(language, using="default"):
    """The stand-in identity for `language` if it was ever recorded, else
    None — WITHOUT creating one (a refusal must write nothing)."""
    from groups.models import RuntimeIdentity

    return (RuntimeIdentity.objects.using(using)
            .filter(provider=STANDIN_PROVIDER, language_key=language)
            .order_by("-pk").first())


def canonical_reference_problems(version, using="default"):
    """
    (language, reference, problems): the reference-language reference in
    force for `version` — approved, active, unmodified since approval, of
    exactly this question and language.
    """
    language = (version.manifest or {}).get("reference_language") or "python"
    reference = reference_for(version.question_id, language, using)
    if reference is None:
        return language, None, [
            f"no approved, active {language} reference for question "
            f"{version.question_id} (the version's reference language)"]
    problems = []
    if reference.question_id != version.question_id:
        problems.append(f"reference {reference.pk} belongs to another "
                        f"question")
    if not reference.has_valid_approval_provenance:
        problems.append(f"reference {reference.pk} was modified after "
                        f"approval; its source is not what was approved")
    return language, reference, problems


def canonical_oracle_problems(version, spec, runtime_identity, runner,
                              using="default"):
    """
    Every reason the canonical Oracle must not run — checked BEFORE any row
    (T6). Returns (language, reference, certification state, problems).
    """
    from groups.models import QuestionVersion

    problems = []
    if version.origin != QuestionVersion.ORIGIN_PIPELINE:
        problems.append(f"version {version.pk} is not a canonical version")
    language, reference, ref_problems = canonical_reference_problems(
        version, using)
    problems += ref_problems
    if runtime_identity is None:
        problems.append("no runtime identity: an execution that names no "
                        "runtime proves nothing about where it ran")
        return language, reference, None, problems
    if runtime_identity.language_key != language:
        problems.append(f"runtime identity {runtime_identity.pk} is for "
                        f"{runtime_identity.language_key}, not the reference "
                        f"language {language}")
    problems += runner_pairing_problems(runner, runtime_identity, using)
    state = td.certification_state(version, language, runtime_identity,
                                   using=using)
    if state.state != td.CERTIFIED:
        problems.append(
            f"the reference language {language} is not CERTIFIED on runtime "
            f"{runtime_identity.pk} for version {version.pk} ({state.state}: "
            f"{state.reasons[:2]}); certify it first (T6: a run counts only "
            f"through a binding certified before it ran)")
    elif reference is not None:
        from groups.models import LanguageCertification

        header = LanguageCertification.objects.using(using).filter(
            pk=state.source).first()
        if header is None or not reference_matches(header, reference):
            problems.append(
                f"the {language} certification on runtime "
                f"{runtime_identity.pk} did not measure reference "
                f"{reference.pk} at its current revision; re-certify")
    return language, reference, state, problems


def _oracle_row(version, reference, language, case, stdin, output, status,
                runtime_identity, operator, outcome):
    from groups.models import OracleExecution

    return OracleExecution(
        question_id=version.question_id, reference=reference,
        reference_source_hash=reference.source_hash or "",
        language=language,
        case_digest=sha(json.dumps(case.to_json(), sort_keys=True)),
        input_digest=sha(stdin), produced_output=output,
        output_digest=sha(output),
        # Legacy contract names only (GR-94); the wire contract is in
        # executor.
        execution_contract_version="", status=status,
        executed_at=timezone.now(),
        executor={"operator": getattr(operator, "username", None),
                  "runner": ("local-standin" if is_standin(runtime_identity)
                             else runtime_identity.provider),
                  "wire_contract": CANONICAL_WIRE_CONTRACT,
                  "outcome": outcome},
        runtime_identity=runtime_identity, question_version=version,
        source_class=OracleExecution.SOURCE_HUMAN, case_id=case.id)


def _execute_case(spec, case, harness, language, reference, runner, runs):
    """(case outcome, outputs, detail, oracle status) for one case."""
    from groups import execution_status, oracle as oracle_module
    from groups.models import OracleExecution

    stdin = grading.stdin_for(spec, case)
    source = grading.build(harness, language, reference.source_code)
    outputs = []
    for _ in range(runs):
        try:
            verdict = runner(source, language, stdin)
        except Exception as exc:                             # noqa: BLE001
            from groups import judge0_diagnostics
            return (CASE_UNAVAILABLE, outputs,
                    f"the runner raised {type(exc).__name__}: "
                    f"{judge0_diagnostics.sanitize(str(exc))}"[:300],
                    OracleExecution.STATUS_ERROR)
        run = execution_status.classify_judge0(verdict)
        if not run.attributable:
            # GR-121: the provider, never the reference.
            return (CASE_UNAVAILABLE, outputs, run.describe()[:300],
                    OracleExecution.STATUS_ERROR)
        if not run.ran_to_completion and \
                oracle_module.is_possible_contention(run):
            return (CASE_UNAVAILABLE, outputs,
                    f"possible provider contention: {run.describe()}"[:300],
                    OracleExecution.STATUS_ERROR)
        if not run.ran_to_completion:
            return (CASE_EXECUTION_FAILED, outputs, run.describe()[:300],
                    OracleExecution.STATUS_FAILED)
        outputs.append(k.extract_result(str(verdict.get("stdout") or ""))
                       or "")
    if len(set(outputs)) != 1:
        return (CASE_NONDETERMINISTIC, outputs,
                f"{runs} identical runs disagreed",
                OracleExecution.STATUS_NONDETERMINISTIC)
    return CASE_OK, outputs, "", OracleExecution.STATUS_SUCCESS


def oracle_execute_canonical(version, *, runner, runtime_identity, operator,
                             using="default", runs=ORACLE_REQUIRED_RUNS,
                             report=None, before_commit=None):
    """
    Run the reference-language reference on every spec case `runs` times
    and record every execution (QP-G91: the body of `oracle_execute
    --version`). Refuses (CertificationRefused) BEFORE any row when the
    reference is missing, stale or not the one the certification measured,
    or the reference language is not CERTIFIED on `runtime_identity` (T6).

    Per case: a provider failure, a runner that raised, or possible
    contention is CASE_UNAVAILABLE (an ERROR row, never negative evidence
    about the reference, GR-121); a compile/runtime failure of the reference
    is EXECUTION_FAILED (a FAILED row); disagreeing runs are
    NONDETERMINISTIC; otherwise `runs` SUCCESS rows carrying the result
    payload, reconciled against the spec's expected value through the
    declared comparator (AGREEMENT / CONFLICT). Every row carries case_id,
    question_version, runtime_identity and source class H.

    Returns the recorded rows; `report`, if a list, receives one dict per
    case.
    """
    spec, problem = question_versions.spec_for(version, using)
    if spec is None:
        raise CertificationRefused(problem or "not a canonical version")
    language, reference, _state, problems = canonical_oracle_problems(
        version, spec, runtime_identity, runner, using)
    if problems:
        raise CertificationRefused("; ".join(problems))
    harness = question_versions.version_artifact(version, "harness",
                                                 language, using)
    if harness is None:
        raise CertificationRefused(f"version {version.pk} records no "
                                   f"{language} harness")
    planned = []
    for case in spec.cases:
        outcome, outputs, detail, status = _execute_case(
            spec, case, harness, language, reference, runner, runs)
        stdin = grading.stdin_for(spec, case)
        if outcome == CASE_OK:
            recon = (RECON_AGREEMENT
                     if rejudge(spec, case, outputs[0]) == grading.ACCEPTED
                     else RECON_CONFLICT)
            rows = [_oracle_row(version, reference, language, case, stdin,
                                outputs[0], status, runtime_identity,
                                operator, recon) for _ in range(runs)]
        else:
            recon = None
            rows = [_oracle_row(version, reference, language, case, stdin,
                                outputs[0] if outputs else "", status,
                                runtime_identity, operator, outcome)]
        planned.append((case, outcome, recon, detail, rows))
    if getattr(runner, "incomplete", False):
        # QP-G94 (GR-148, corrects E-08): a Judge0 run the provider
        # interrupted records NOTHING — not even UNAVAILABLE rows. Its
        # completed executions stay in the execution ledger, and a resume
        # (`--resume RUN_ID`) replays them without paying again.
        raise (getattr(runner, "fatal", None)
               or judge0_certification.Judge0RunInterrupted(
                   "the Oracle run is incomplete", outcome="INCOMPLETE"))
    recorded = []
    with transaction.atomic(using=using):
        for _case, _outcome, _recon, _detail, rows in planned:
            for row in rows:
                row.save(using=using)
                recorded.append(row)
        if before_commit is not None:
            before_commit(recorded)
    if isinstance(report, list):
        report.extend({"case_id": case.id, "outcome": outcome,
                       "reconciliation": recon, "detail": detail,
                       "rows": [row.pk for row in rows]}
                      for case, outcome, recon, detail, rows in planned)
    return recorded


# ═══════════════════════════════════════════════════════════════════════
# The canonical quality gate (QP-G91, S8): the SAME gate
# (`hidden_test_quality.evaluate_suite`, GR-120 attribution included) on a
# canonical spec, with its execution plan built from the canonical seam.
# ═══════════════════════════════════════════════════════════════════════

class CanonicalGateRefused(ValueError):
    """The canonical campaign cannot be measured as given; nothing ran."""


def canonical_gate_cases(spec):
    """
    The spec's cases in SPEC ORDER as the gate's case dicts: the wire input
    the harness reads, the canonical expected value (shown and used for the
    duplicate check only — kills are judged by `canonical_grading.judge`),
    and the first category (all categories are passed separately).
    """
    return [{"stdin": grading.stdin_for(spec, case),
             "expected_output": json.dumps(case.expected, sort_keys=True,
                                           separators=(",", ":")),
             "category": (str(case.categories[0]) if case.categories
                          else "")}
            for case in spec.cases]


def canonical_quality_plan(spec, harness, cases):
    """
    The ONE canonical execution plan (the canonical counterpart of
    `GradingService.quality_execution_plan`): a mutant is built into the
    version's own harness by `canonical_grading.build`, fed the case's wire
    input unchanged, and judged by `canonical_grading.judge` through the
    spec's comparator — exactly as certification and the canonical Oracle
    judge.
    """
    from groups import hidden_test_quality as quality

    by_case = {id(case): spec_case for case, spec_case in zip(cases,
                                                              spec.cases)}

    def judge(case, verdict):
        return grading.judge(spec, by_case[id(case)], verdict).outcome == \
            grading.ACCEPTED

    return quality.ExecutionPlan(
        build_executable=lambda source, language: grading.build(
            harness, language, source),
        prepare_stdin=lambda stdin, language: stdin,
        judge=judge)


def evaluate_canonical_suite(spec, harness, language, mutants, runner,
                             contract, *, substitutions=()):
    """
    Refuses (CanonicalGateRefused) before executing anything when a mutant
    is in another language than the reference — the binding frames only the
    reference language's harness — or the kind is one canonical grading
    cannot judge yet (GR-138: a kind that never reaches ACCEPTED would turn
    every mutant into a false kill).
    """
    from groups import hidden_test_quality as quality

    if not isinstance(spec.kind, k.FunctionKind):
        raise CanonicalGateRefused(
            f"canonical grading does not judge {spec.kind.kind} problems "
            f"yet (GR-138); a gate on it would count false kills")
    foreign = sorted({m.language for m in mutants if m.language != language})
    if foreign:
        raise CanonicalGateRefused(
            f"mutant language(s) {foreign} differ from the reference "
            f"language {language}: the canonical binding frames only the "
            f"reference language's harness")
    cases = canonical_gate_cases(spec)
    return quality.evaluate_suite(
        cases, mutants, runner, contract,
        plan=canonical_quality_plan(spec, harness, cases),
        substitutions=substitutions,
        case_categories=[c.categories for c in spec.cases])
