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


def _mentions_question(node):
    return any(isinstance(n, ast.Name) and n.id == "Question"
               for n in ast.walk(node))


class _FunctionScan(ast.NodeVisitor):
    """Names bound to a Question within one function body."""

    def __init__(self):
        self.question_names = set()

    def visit_Assign(self, node):
        if _mentions_question(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.question_names.add(target.id)
        self.generic_visit(node)

    def visit_For(self, node):
        if isinstance(node.target, ast.Name) and _mentions_question(node.iter):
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

    def add(node, kind, detail):
        sites.append(WriteSite(path, getattr(node, "lineno", 0), kind,
                               detail[:120]))

    # Names bound to Questions, per function (module level counts too).
    scopes = [tree] + [n for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    bound_by_scope = {}
    for scope in scopes:
        scanner = _FunctionScan()
        for stmt in getattr(scope, "body", []):
            scanner.visit(stmt)
        bound_by_scope[id(scope)] = scanner.question_names

    def bound_for(node):
        names = set(bound_by_scope[id(tree)])
        for scope in scopes[1:]:
            if scope.lineno <= node.lineno <= getattr(scope, "end_lineno",
                                                      scope.lineno):
                names |= bound_by_scope[id(scope)]
        return names

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "Question":
                add(node, "CONSTRUCTOR", "Question(...)")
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
                if (len(chain) >= 3 and chain[0] == "Question"
                        and chain[1] in ("objects", "_default_manager")
                        and method in WRITE_METHODS):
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
