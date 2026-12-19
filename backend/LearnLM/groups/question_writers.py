"""
Who can write a Question? (D-core Phase 0)

PURE. A static scan of the repository's Python source for every site that can
create, change or delete a `Question` row, and the REGISTRY of the sites that
are allowed to — each with the guardrails it must carry.

`test_question_writer_guard` runs the scan in CI and fails when:

  * a write site appears in a file the registry does not name (a new,
    uncontrolled writer);
  * a registered SAFE_PIPELINE_WRITER no longer carries its guardrails;
  * a registry entry no longer has any write site (the registry must stay an
    exact inventory, not a list of things that once existed);
  * anything is classified LEGACY_UNSAFE or UNKNOWN.

── Why static, and what it cannot see ──────────────────────────────────────

The runtime defences are elsewhere: the model and queryset refuse deletion, a
trigger refuses DELETE in SQL, the admin is view-only, and production writers
run under column-scoped roles. This scan's job is earlier — to stop a NEW
writer being merged at all. It recognises writes through the manager
(`Question.objects…create/update/delete/...`), the constructor, related
managers (`…question_set.create`), raw SQL against `groups_question`,
assignments to Question-only fields, and `.save()`/`.delete()` on a name the
same function bound to a Question query (or a parameter conventionally named
for one).

It cannot follow a Question through arbitrary data flow — a row passed
through three helpers under an unrelated name is invisible to it. That gap is
why the runtime defences exist; the two together are the guard.
"""

import ast
import os
import re
import subprocess
from dataclasses import dataclass, field

#: Classifications from the Phase 0 audit brief.
SAFE_PIPELINE_WRITER = "SAFE_PIPELINE_WRITER"
READ_ONLY = "READ_ONLY"
LEGACY_UNSAFE = "LEGACY_UNSAFE"
MIGRATION_ONLY = "MIGRATION_ONLY"
UNKNOWN = "UNKNOWN"

#: Manager / queryset methods that write.
WRITE_METHODS = frozenset({
    "create", "bulk_create", "bulk_update", "update", "update_or_create",
    "get_or_create", "delete",
})

#: Fields that exist only on Question: an assignment to one of these is a
#: Question write whatever the receiver is called.
QUESTION_ONLY_FIELDS = frozenset({
    "boilerplate_code", "hidden_test_cases", "hidden_wrapper_code",
    "trust_state", "verified_language", "execution_contract_version",
    "base_difficulty",
})

#: Every Question column. Assigning one of these to a name known to hold a
#: Question is a write.
QUESTION_FIELDS = QUESTION_ONLY_FIELDS | {
    "topic", "topic_id", "title", "content", "status",
}

#: Receivers that conventionally hold a Question in this codebase, for a
#: Question that arrives as a parameter rather than from a query the scan can
#: see. Deliberately narrow: `locked` and `q_<x>` also name mastery rows and
#: skill rows, and a name bound to a Question query is caught by data flow
#: whatever it is called.
_QUESTION_NAME = re.compile(r"^(q|q\d+|question|\w+_question)$")

_SQL_WRITE = re.compile(
    r"\b(insert\s+into|update|delete\s+from|truncate)\s+\"?groups_question\"?"
    r"(\s|$|;)", re.IGNORECASE)

#: Directories never scanned.
_SKIP_DIRS = frozenset({".venv", "venv", "node_modules", "__pycache__",
                        "build", "dist", ".git"})


@dataclass(frozen=True)
class WriteSite:
    path: str          # repository-relative, forward slashes
    line: int
    kind: str
    detail: str


@dataclass(frozen=True)
class Entry:
    classification: str
    reason: str
    #: Call names (the last attribute of the callee) that must ALL appear in
    #: the file. Only enforced for SAFE_PIPELINE_WRITER.
    guardrails: tuple = field(default=())


def is_test_file(name):
    """
    Test modules are exempt: they build fixtures. `*_tests.py` is NOT treated
    as a test here even though pytest.ini collects it — in this repository
    every such file is a command (`remediate_hidden_tests`,
    `expand_hidden_tests`, ...), and exempting them hid two real writers.
    """
    return name.startswith("test_") or name in ("tests.py", "conftest.py")


def _chain(node):
    """['Question', 'objects', 'filter', 'update'] for a call chain."""
    parts = []
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        if isinstance(node, ast.Call):
            node = node.func
        elif isinstance(node, ast.Subscript):
            node = node.value
        else:
            parts.append(node.attr)
            node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return list(reversed(parts))


_MANAGERS = ("objects", "_default_manager", "_base_manager")


def model_aliases(tree, model="Question"):
    """
    Every name this module uses for the `model` CLASS: the class name itself,
    `import ... as X`, and `X = Model` rebinding. (Pre-audit the scan knew
    only the literal name, so `from groups.models import Question as Q;
    Q.objects.create(...)` was an invisible writer.)
    """
    names = {model}
    changed = True
    while changed:
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == model and alias.asname and \
                            alias.asname not in names:
                        names.add(alias.asname)
                        changed = True
            elif isinstance(node, ast.Assign) and \
                    isinstance(node.value, ast.Name) and \
                    node.value.id in names:
                for target in node.targets:
                    if isinstance(target, ast.Name) and \
                            target.id not in names:
                        names.add(target.id)
                        changed = True
    return names


def _is_model_lookup(call, model, held):
    """`apps.get_model('groups', 'Question')`, `type(question)`."""
    func = call.func
    name = func.attr if isinstance(func, ast.Attribute) else (
        func.id if isinstance(func, ast.Name) else "")
    if name == "get_model":
        return any(isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                   and (arg.value == model or arg.value.endswith("." + model))
                   for arg in call.args)
    if name == "type" and call.args and isinstance(call.args[0], ast.Name):
        return call.args[0].id in held
    return False


def _names_model(node, aliases):
    """`Question`, an alias of it, or `<module>.Question`."""
    if isinstance(node, ast.Name):
        return node.id in aliases
    if isinstance(node, ast.Attribute):
        return node.attr in aliases
    return False


def reaches_manager(expr, aliases, model="Question", querysets=(),
                    held=()):
    """
    Whether `expr` — the receiver of a write method — is the model's manager
    or a queryset derived from it, however it was reached: `Question.objects`,
    `models.Question.objects`, `Q.objects` for an alias, `getattr(Question,
    'objects')`, `apps.get_model(..., 'Question').objects`,
    `type(question).objects`, or a name the same function bound to one.
    """
    node = expr
    while True:
        if isinstance(node, ast.Attribute):
            if node.attr in _MANAGERS:
                base = node.value
                if _names_model(base, aliases):
                    return True
                if isinstance(base, ast.Call) and \
                        _is_model_lookup(base, model, held):
                    return True
            node = node.value
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "getattr" and \
                    node.args and _names_model(node.args[0], aliases):
                return True
            node = func
        elif isinstance(node, ast.Subscript):
            node = node.value
        elif isinstance(node, ast.Name):
            return node.id in querysets
        else:
            return False


def _names_in(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _mentions_question(node, aliases=frozenset({"Question"})):
    return any((isinstance(n, ast.Name) and n.id in aliases)
               or (isinstance(n, ast.Attribute) and n.attr in aliases)
               for n in ast.walk(node))


class _FunctionScan(ast.NodeVisitor):
    """Names bound to a Question (or a Question queryset) in one body."""

    def __init__(self, aliases=frozenset({"Question"})):
        self.aliases = aliases
        self.question_names = set()
        self.queryset_names = set()

    def visit_Assign(self, node):
        if _mentions_question(node.value, self.aliases):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.question_names.add(target.id)
        if reaches_manager(node.value, self.aliases,
                           querysets=self.queryset_names):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.queryset_names.add(target.id)
        self.generic_visit(node)

    def visit_For(self, node):
        if isinstance(node.target, ast.Name) and \
                _mentions_question(node.iter, self.aliases):
            self.question_names.add(node.target.id)
        self.generic_visit(node)


def _holds_question(name, bound):
    return name in bound or bool(_QUESTION_NAME.match(name))


def scan_source(source, path):
    """Every Question write site in one file's source."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [WriteSite(path, exc.lineno or 0, "PARSE_ERROR", str(exc))]

    sites = []
    aliases = model_aliases(tree)

    def add(node, kind, detail):
        sites.append(WriteSite(path, getattr(node, "lineno", 0), kind,
                               detail[:120]))

    # Names bound to Questions, per function (module level counts too).
    scopes = [tree] + [n for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    bound_by_scope, querysets_by_scope = {}, {}
    for scope in scopes:
        scanner = _FunctionScan(aliases)
        for stmt in getattr(scope, "body", []):
            scanner.visit(stmt)
        bound_by_scope[id(scope)] = scanner.question_names
        querysets_by_scope[id(scope)] = scanner.queryset_names

    def in_scope(node, table):
        names = set(table[id(tree)])
        for scope in scopes[1:]:
            if scope.lineno <= node.lineno <= getattr(scope, "end_lineno",
                                                      scope.lineno):
                names |= table[id(scope)]
        return names

    def bound_for(node):
        return in_scope(node, bound_by_scope)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if _names_model(func, aliases) and not (
                    isinstance(func, ast.Attribute)
                    and not isinstance(func.value, ast.Name)):
                add(node, "CONSTRUCTOR", f"{ast.unparse(func)}(...)")
            if isinstance(func, ast.Name) and func.id == "setattr" \
                    and len(node.args) >= 2:
                receiver, attr = node.args[0], node.args[1]
                if isinstance(attr, ast.Constant) and \
                        attr.value in QUESTION_ONLY_FIELDS:
                    add(node, "SETATTR", f"setattr(..., {attr.value!r})")
                elif isinstance(receiver, ast.Name) and \
                        _holds_question(receiver.id, bound_for(node)):
                    add(node, "SETATTR", f"setattr({receiver.id}, ...)")
            if isinstance(func, ast.Attribute):
                chain = _chain(func)
                method = func.attr
                held = bound_for(node)
                if method in WRITE_METHODS and reaches_manager(
                        func.value, aliases,
                        querysets=in_scope(node, querysets_by_scope),
                        held={n for n in held} | {
                            n for n in _names_in(func.value)
                            if _QUESTION_NAME.match(n)}):
                    add(node, "MANAGER_" + method.upper(), ".".join(chain))
                elif method in WRITE_METHODS and "question_set" in chain:
                    add(node, "RELATED_" + method.upper(), ".".join(chain))
                elif method in ("save", "delete") and \
                        isinstance(func.value, ast.Name) and \
                        _holds_question(func.value.id, bound_for(node)):
                    add(node, "INSTANCE_" + method.upper(),
                        f"{func.value.id}.{method}()")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) \
                else [node.target]
            for target in targets:
                if not isinstance(target, ast.Attribute):
                    continue
                receiver = target.value
                held = isinstance(receiver, ast.Name) and _holds_question(
                    receiver.id, bound_for(node))
                if target.attr in QUESTION_ONLY_FIELDS or (
                        held and target.attr in QUESTION_FIELDS):
                    add(node, "ASSIGN", ast.unparse(target))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _SQL_WRITE.search(node.value):
                add(node, "RAW_SQL", node.value.strip().replace("\n", " "))
    return sorted(set(sites), key=lambda s: (s.line, s.kind, s.detail))


def python_files(root):
    """
    Repository-relative paths of tracked, non-test Python files under `root`.

    Tracked files only, when git is available: an untracked scratch script on
    one developer's machine is not part of the repository and must not fail
    CI. Falls back to a directory walk without git.
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "--", "*.py"], cwd=root, capture_output=True,
            text=True, check=True, timeout=60).stdout.splitlines()
        paths = [p.strip() for p in listed if p.strip()]
    except (OSError, subprocess.SubprocessError):
        paths = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                if name.endswith(".py"):
                    rel = os.path.relpath(os.path.join(dirpath, name), root)
                    paths.append(rel.replace(os.sep, "/"))
    out = []
    for rel in paths:
        parts = rel.split("/")
        if any(part in _SKIP_DIRS for part in parts):
            continue
        if is_test_file(parts[-1]):
            continue
        out.append(rel)
    return sorted(out)


def scan_repository(root):
    """{path: [WriteSite, ...]} for every file with at least one site."""
    found = {}
    for rel in python_files(root):
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            continue
        with open(full, encoding="utf-8") as handle:
            sites = scan_source(handle.read(), rel)
        if sites:
            found[rel] = sites
    return found


def called_names(source):
    """The final attribute/name of every call in `source`."""
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                names.add(func.attr)
            elif isinstance(func, ast.Name):
                names.add(func.id)
    return names


# ═══════════════════════════════════════════════════════════════════════
# THE REGISTRY — every file allowed to contain a Question write site.
# Paths are relative to backend/LearnLM.
# ═══════════════════════════════════════════════════════════════════════

#: The guardrails every gated repair-family command carries: the operator /
#: production / role / privilege / confirmation gates (`run_gates`), a
#: write-ahead pre-image (`require_pre_image`), a row lock
#: (`select_for_update`), a column-scoped save (`save` with update_fields is
#: checked as a site detail) and an append-only audit row (`record_action`).
_REPAIR_GUARDRAILS = ("run_gates", "require_pre_image", "select_for_update",
                      "record_action")

REGISTRY = {
    # ── QP-G92 local rehearsal (synthetic, local-only) ──────────────────
    "scripts/qpg92_local_reseed_rehearsal.py": Entry(
        SAFE_PIPELINE_WRITER,
        "QP-G92 local reseed rehearsal: one synthetic DRAFT question per "
        "rehearsal, only on a fresh, marker-commented, loopback "
        "(test_)learnlm_g92_reseed* database; every later write is a "
        "gated command",
        ("check_arguments", "setup_django", "assert_rehearsal_database")),
    "scripts/qpg95_canary_campaign.py": Entry(
        SAFE_PIPELINE_WRITER,
        "QP-G95 Judge0 canary campaign: one non-production DRAFT canary "
        "question per campaign, only on a fresh, marker-commented, loopback "
        "learnlm_g95_*canary* database whose default and canary aliases are "
        "the same database; every later write is a gated command",
        ("check_arguments", "setup_django", "verify_campaign_target")),
    # ── gated pipeline writers ──────────────────────────────────────────
    "groups/management/commands/question_status.py": Entry(
        SAFE_PIPELINE_WRITER,
        "status lifecycle (incl. RETIRED); status role, pre-image, audit row",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/question_promote.py": Entry(
        SAFE_PIPELINE_WRITER,
        "trust promotion; promote role, digest re-derived under the lock",
        ("resolve_operator", "gate_writing_role", "gate_write_privilege",
         "select_for_update", "digest")),
    "groups/management/commands/question_demote.py": Entry(
        SAFE_PIPELINE_WRITER,
        "trust demotion; promote role, pre-image, audit row",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/remediate_statement.py": Entry(
        SAFE_PIPELINE_WRITER, "STATEMENT_REPAIR: content only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/remediate_hidden_tests.py": Entry(
        SAFE_PIPELINE_WRITER, "hidden-test repair: hidden_test_cases only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/remediate_contract.py": Entry(
        SAFE_PIPELINE_WRITER, "contract repair: execution_contract_version",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/remediate_boilerplate.py": Entry(
        SAFE_PIPELINE_WRITER, "starter repair: boilerplate_code only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/remediate_inputs.py": Entry(
        SAFE_PIPELINE_WRITER, "input repair: hidden_test_cases only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/rotate_suite.py": Entry(
        SAFE_PIPELINE_WRITER, "suite rotation: hidden_test_cases only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/expand_hidden_tests.py": Entry(
        SAFE_PIPELINE_WRITER, "suite expansion: hidden_test_cases only",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/input_repair_pilot.py": Entry(
        SAFE_PIPELINE_WRITER, "M18 input-repair pilot: hidden_test_cases",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/declare_signature.py": Entry(
        SAFE_PIPELINE_WRITER, "signature declaration: boilerplate_code",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/migrate_contract_v2.py": Entry(
        SAFE_PIPELINE_WRITER,
        "v1->v2 contract migration; its UPDATE string is a printed plan",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/reseed_contract.py": Entry(
        SAFE_PIPELINE_WRITER, "reseed contract stage: contract column",
        _REPAIR_GUARDRAILS),
    "groups/management/commands/reseed_statement.py": Entry(
        SAFE_PIPELINE_WRITER, "reseed statement stage: content of a stub",
        _REPAIR_GUARDRAILS),
    "groups/pre_image.py": Entry(
        SAFE_PIPELINE_WRITER,
        "rollback restore: only from a verified pre-image, inside a lock",
        ("select_for_update", "verify")),

    # ── no Question write; the scan's heuristics fire on look-alikes ────
    "groups/deliverability.py": Entry(
        READ_ONLY, "assigns a dataclass field named execution_contract_version"),
    "groups/oracle_pipeline.py": Entry(
        READ_ONLY, "assigns a report field named execution_contract_version"),

    # ── migrations ──────────────────────────────────────────────────────
    "groups/migrations/0053_question_verified_language.py": Entry(
        MIGRATION_ONLY,
        "P2.36 backfill of verified_language for already-verified rows"),
}


def classify(path):
    """The registry entry for `path`, or an UNKNOWN entry."""
    return REGISTRY.get(path, Entry(UNKNOWN, "not in the registry"))


# ═══════════════════════════════════════════════════════════════════════
# Version and evidence tables — ONE writer each (D-core K2, audit F13)
# ═══════════════════════════════════════════════════════════════════════
#
# The same reasoning as the Question registry, for the append-only tables
# trust is derived from. A second code path that creates a QuestionVersion
# or a piece of evidence is a second, unreviewed definition of what that row
# means. Rows are append-only in the database; this stops a new INSERTER.

#: model -> (table, files allowed to write it). An empty tuple means no
#: production code may write it yet (Phase 5 adds the writer, with review).
EVIDENCE_WRITERS = {
    "QuestionVersion": ("groups_questionversion",
                        ("groups/question_versions.py",)),
    "QuestionVersionArtifact": ("groups_questionversionartifact",
                                ("groups/question_versions.py",)),
    "Artifact": ("groups_artifact", ("groups/question_versions.py",)),
    # Phase 5 writers (QP-G90, registered in QP-G92: the guard scans only
    # git-tracked files, so these untracked new files were never scanned
    # before the QP-G90 commit). certification.py records the labelled
    # LOCAL STAND-IN identity, certification evidence and the canonical
    # Oracle rows (T6); every call is behind its command's gates.
    # judge0_certification.py (QP-G91 S12) records the CONFIGURED Judge0
    # runtime's identity and observation before a certification run, after
    # its budget, host and runtime-match checks.
    "RuntimeIdentity": ("groups_runtimeidentity",
                        ("groups/management/commands/runtime_identity.py",
                         "groups/certification.py",
                         "groups/judge0_certification.py")),
    "RuntimeObservation": ("groups_runtimeobservation",
                           ("groups/management/commands/runtime_identity.py",
                            "groups/certification.py",
                            "groups/judge0_certification.py")),
    "OracleExecution": ("groups_oracleexecution",
                        ("groups/provenance.py", "groups/certification.py")),
    "CertificationEvidence": ("groups_certificationevidence",
                              ("groups/certification.py",)),
    "AdequacyReport": ("groups_adequacyreport", ()),
    "EducationalReview": ("groups_educationalreview",
                          ("groups/management/commands/"
                           "educational_review_record.py",)),
    # The QP-G87/QP-G88 authoring evidence (QP-G89, Agent D): one recorder
    # each, reviewed with the evidence chain it belongs to.
    "QualityRun": ("groups_qualityrun",
                   ("groups/authoring_evidence.py",)),
    "QuestionReview": ("groups_questionreview",
                       ("groups/management/commands/question_review_record.py",)),
    # Created by approval; promotion only adds the promotion stamp
    # (`QuestionApproval._MUTABLE_AFTER_CREATION`).
    "QuestionApproval": ("groups_questionapproval",
                         ("groups/management/commands/question_approve.py",
                          "groups/management/commands/question_promote.py")),
    # QP-G94 GR-144: the only reviewed writer of an activation.
    "VersionActivation": ("groups_versionactivation",
                          ("groups/management/commands/activate_version.py",)),
    # QP-G94 GR-148: the durable Judge0 execution ledger, written only by
    # the ledger module (runner journaling; the reconcile/abandon command
    # goes through it).
    "Judge0LedgerRun": ("groups_judge0ledgerrun", ("groups/judge0_ledger.py",)),
    "Judge0LedgerEvent": ("groups_judge0ledgerevent",
                          ("groups/judge0_ledger.py",)),
}

_EVIDENCE_WRITE_METHODS = WRITE_METHODS | {"save"}


def scan_model_writes(source, path, model, table):
    """Every site in one file that can INSERT/UPDATE/DELETE `model` rows."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [WriteSite(path, exc.lineno or 0, "PARSE_ERROR", str(exc))]
    aliases = model_aliases(tree, model)
    sql = re.compile(r"\b(insert\s+into|update|delete\s+from|truncate)\s+\"?"
                     + re.escape(table) + r"\"?(\s|$|;)", re.IGNORECASE)
    # Names bound to an instance built by the constructor or fetched from the
    # manager, anywhere in the module (instances rarely cross functions here).
    bound = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and (
                (isinstance(node.value, ast.Call)
                 and _names_model(node.value.func, aliases))
                or reaches_manager(node.value, aliases, model)):
            bound.update(t.id for t in node.targets if isinstance(t, ast.Name))
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if _names_model(func, aliases):
                sites.append(WriteSite(path, node.lineno, "CONSTRUCTOR",
                                       f"{model}(...)"))
            elif isinstance(func, ast.Attribute) and \
                    func.attr in _EVIDENCE_WRITE_METHODS:
                if reaches_manager(func.value, aliases, model,
                                   querysets=bound):
                    sites.append(WriteSite(path, node.lineno,
                                           "MANAGER_" + func.attr.upper(),
                                           ".".join(_chain(func))))
                elif func.attr in ("save", "delete") and \
                        isinstance(func.value, ast.Name) and \
                        func.value.id in bound:
                    sites.append(WriteSite(path, node.lineno,
                                           "INSTANCE_" + func.attr.upper(),
                                           f"{func.value.id}.{func.attr}()"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and sql.search(node.value):
            sites.append(WriteSite(path, node.lineno, "RAW_SQL",
                                   node.value.strip()[:120]))
    return sorted(set(sites), key=lambda s: (s.line, s.kind, s.detail))


def scan_evidence_writers(root):
    """{model: {path: [WriteSite]}} over tracked, non-test source."""
    found = {model: {} for model in EVIDENCE_WRITERS}
    for rel in python_files(root):
        if "/migrations/" in rel:
            continue                    # schema, not a write path
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            continue
        with open(full, encoding="utf-8") as handle:
            source = handle.read()
        for model, (table, _allowed) in EVIDENCE_WRITERS.items():
            if model not in source and table not in source:
                continue
            sites = scan_model_writes(source, rel, model, table)
            if sites:
                found[model][rel] = sites
    return found
