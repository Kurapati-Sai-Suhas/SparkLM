"""
QP-G90 (GR-113) — the privilege boundary around the evidence tables.

The append-only triggers on the evidence tables are ROW triggers: they do not
fire on TRUNCATE, and a table OWNER can disable them. So the triggers are
only as strong as three facts, each pinned here:

  1. no application role OWNS an evidence table, and no grant list in the
     repository gives an application role TRUNCATE, DELETE, TRIGGER, ALL,
     ownership or a grant option on one — checked both on the text of every
     `*_GRANTS` tuple and on a live role built from it (PostgreSQL's own
     `has_table_privilege`, inside a rolled-back transaction);
  2. no production module disables a trigger (`DISABLE TRIGGER`,
     `session_replication_role = replica`) or changes an owner;
  3. the one test-only bypass, `groups.conftest.bypassing_append_only`, is
     defined only there and no production module imports a test module.

"Production module": a .py file under backend/LearnLM that is not a test
file (test_*.py, *_tests.py, tests.py), not a conftest.py, not under
migration_probes/, and does not import pytest.
"""

import ast
import pathlib
import re

import pytest
from django.db import connection

from groups.management.commands import _preimage_ops as ops

ROOT = pathlib.Path(__file__).resolve().parent.parent  # backend/LearnLM

#: Tables whose rows are evidence: append-only or insert-and-stamp records
#: that an approval, a promotion, a publication or a learner result rests on.
EVIDENCE_TABLES = (
    # QP-G87/QP-G88
    "groups_qualityrun", "groups_questionreview", "groups_questionapproval",
    # Oracle and remediation trail (P2.7)
    "groups_oracleexecution", "groups_remediationaction",
    "groups_questionpreimage",
    # D-core (0055–0060)
    "groups_runtimeidentity", "groups_runtimeobservation", "groups_artifact",
    "groups_questionversion", "groups_questionversionartifact",
    "groups_certificationevidence", "groups_adequacyreport",
    "groups_educationalreview",
)

#: Evidence tables no role may UPDATE on any column. QuestionApproval is
#: excluded: promotion stamps `promoted_at`/`promoted_by_id` (column-scoped,
#: GR-110 analyses tightening that at the database).
APPEND_ONLY = tuple(t for t in EVIDENCE_TABLES
                    if t != "groups_questionapproval")


def grant_lists():
    """{name: tuple of GRANT templates} for every `*_GRANTS` in _preimage_ops."""
    found = {name: value for name, value in vars(ops).items()
             if name.isupper() and name.endswith("_GRANTS")
             and isinstance(value, tuple)
             and all(isinstance(line, str) for line in value)}
    assert {"APPROVAL_ROLE_GRANTS", "QUALITY_RUN_ROLE_GRANTS",
            "REVIEW_RECORD_ROLE_GRANTS", "PROMOTION_ROLE_GRANTS",
            "STATUS_ROLE_GRANTS"} <= set(found), sorted(found)
    return found


def application_roles():
    roles = set()
    for name, value in vars(ops).items():
        if name.isupper() and name.endswith("_ROLES") and isinstance(
                value, (set, frozenset, tuple)):
            roles.update(value)
    return roles


GRANT = re.compile(r"^\s*GRANT\s+(?P<privileges>.+?)\s+ON\s+(?:TABLE\s+)?"
                   r"(?P<target>.+?)\s+TO\s+(?P<grantee>\S+)(?P<rest>.*)$",
                   re.IGNORECASE)


# ═════════════════════════════════════════════════════════════
# 1. Grants and ownership
# ═════════════════════════════════════════════════════════════

def destructive_grants(lists):
    """Every grant line in `lists` that gives a destructive privilege on an
    evidence table (text check)."""
    problems = []
    for name, lines in lists.items():
        for line in lines:
            upper = line.upper()
            if "OWNER" in upper or "GRANT OPTION" in upper:
                problems.append(f"{name}: {line}")
                continue
            match = GRANT.match(line)
            assert match, f"{name}: unparsed grant {line!r}"
            target = match["target"].strip().lower()
            if target.startswith(("database", "schema")):
                continue
            if "all tables" in target:
                problems.append(f"{name}: schema-wide grant {line}")
                continue
            privileges = match["privileges"].upper()
            if target in EVIDENCE_TABLES:
                for bad in ("ALL", "TRUNCATE", "DELETE", "TRIGGER"):
                    if re.search(rf"\b{bad}\b", privileges):
                        problems.append(f"{name}: {bad} on {target}")
                # Table-level UPDATE = every column.
                if re.search(r"\bUPDATE\b(?!\s*\()", privileges):
                    problems.append(f"{name}: table-level UPDATE on {target}")
                if (target in APPEND_ONLY
                        and re.search(r"\bUPDATE\b", privileges)):
                    problems.append(f"{name}: UPDATE on append-only {target}")
    return problems


def test_no_grant_list_gives_a_destructive_privilege_on_evidence():
    assert destructive_grants(grant_lists()) == []


#: A deliberately bad list: proves both checks CAN fail (the RED evidence for
#: an invariant that already holds).
BAD_GRANTS = (
    "GRANT SELECT, DELETE ON groups_qualityrun TO {role}",
    "GRANT TRUNCATE ON groups_artifact TO {role}",
    "GRANT UPDATE ON groups_questionapproval TO {role}",
    "GRANT UPDATE (decision) ON groups_educationalreview TO {role}",
)


def test_the_text_check_catches_a_destructive_grant():
    assert destructive_grants({"BAD": BAD_GRANTS}) == [
        "BAD: DELETE on groups_qualityrun",
        "BAD: TRUNCATE on groups_artifact",
        "BAD: table-level UPDATE on groups_questionapproval",
        "BAD: UPDATE on append-only groups_educationalreview",
    ]


@pytest.mark.django_db
def test_no_application_role_is_the_owner_and_the_owner_is_never_allowed():
    roles = application_roles()
    assert roles, "no application roles found"
    # The production owner is refused by name, and in no allow-list.
    assert "neondb_owner" in ops.REFUSED_ROLES
    assert "neondb_owner" not in roles
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, pg_get_userbyid(c.relowner) FROM pg_class c "
            "WHERE c.relname = ANY(%s) AND c.relkind IN ('r', 'p')",
            [list(EVIDENCE_TABLES)])
        owners = dict(cursor.fetchall())
    assert set(owners) == set(EVIDENCE_TABLES), set(EVIDENCE_TABLES) - set(owners)
    assert not set(owners.values()) & roles, owners


def held_privileges(list_name, lines):
    """What a NOLOGIN role built from `lines` can do to evidence, per
    PostgreSQL. CREATE ROLE and GRANT are transactional: called inside a
    test's transaction, the role is rolled back with it."""
    role = f"g90c_priv_{list_name.lower()}"[:63]
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        database = cursor.fetchone()[0]
        cursor.execute(f"CREATE ROLE {role} NOLOGIN")
        for line in lines:
            cursor.execute(line.format(role=role, database=f'"{database}"'))
        held = []
        for table in EVIDENCE_TABLES:
            cursor.execute(
                "SELECT has_table_privilege(%s, %s, 'TRUNCATE'), "
                "       has_table_privilege(%s, %s, 'DELETE'), "
                "       has_table_privilege(%s, %s, 'TRIGGER'), "
                "       has_any_column_privilege(%s, %s, 'UPDATE'), "
                "       pg_has_role(%s, (SELECT relowner FROM pg_class "
                "                        WHERE relname = %s "
                "                          AND relkind IN ('r', 'p')), "
                "                   'MEMBER')",
                [role, table] * 4 + [role, table])
            truncate, delete, trigger, update, owner = cursor.fetchone()
            for privilege, has in (("TRUNCATE", truncate),
                                   ("DELETE", delete), ("TRIGGER", trigger),
                                   ("OWNER-MEMBER", owner)):
                if has:
                    held.append(f"{privilege} on {table}")
            if update and table in APPEND_ONLY:
                held.append(f"UPDATE on append-only {table}")
    return held


@pytest.mark.django_db
@pytest.mark.parametrize("list_name", sorted(grant_lists()))
def test_a_role_built_from_each_grant_list_cannot_destroy_evidence(list_name):
    assert held_privileges(list_name, grant_lists()[list_name]) == []


@pytest.mark.django_db
def test_the_live_check_catches_a_destructive_grant():
    # (QuestionApproval's table-level UPDATE is the text check's to catch:
    # the live check allows column UPDATE there for the promotion stamp.)
    assert held_privileges("BAD", BAD_GRANTS) == [
        "DELETE on groups_qualityrun",
        "TRUNCATE on groups_artifact",
        "UPDATE on append-only groups_educationalreview",
    ]


# ═════════════════════════════════════════════════════════════
# 2–3. Production code never disables a trigger or imports the bypass
# ═════════════════════════════════════════════════════════════

def production_modules():
    skip_dirs = {".venv", "venv", "site-packages", "node_modules",
                 "migration_probes", "__pycache__", "tests"}
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT)
        if skip_dirs & set(relative.parts):
            continue
        name = path.name
        if (name.startswith("test_") or name.endswith("_tests.py")
                or name in ("tests.py", "conftest.py")):
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {alias.name.split(".")[0]
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Import) for alias in node.names}
        imported |= {(node.module or "").split(".")[0]
                     for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom)}
        if "pytest" in imported:
            continue                      # test support, not shipped code
        yield relative.as_posix(), source, tree


DISABLING = re.compile(
    r"DISABLE\s+(?:ALWAYS\s+)?TRIGGER|session_replication_role"
    r"|DISABLE\s+RULE|OWNER\s+TO",
    re.IGNORECASE)


def test_the_production_scan_sees_the_code_it_must():
    names = {name for name, _source, _tree in production_modules()}
    for expected in ("groups/models.py",
                     "groups/management/commands/question_promote.py",
                     "groups/migrations/0061_dcore_reverse_guard.py"):
        assert expected in names, expected


def test_no_production_module_disables_a_trigger_or_changes_an_owner():
    offenders = [f"{name}: {match.group(0)}"
                 for name, source, _tree in production_modules()
                 for match in DISABLING.finditer(source)]
    assert offenders == []


def test_the_append_only_bypass_lives_only_in_test_support():
    import groups.conftest as support
    assert callable(support.bypassing_append_only)

    offenders = []
    for name, source, tree in production_modules():
        # Code, not prose: a docstring may name the bypass (0063 does).
        for node in ast.walk(tree):
            used = ((isinstance(node, ast.Name) and node.id)
                    or (isinstance(node, ast.Attribute) and node.attr)
                    or (isinstance(node, ast.alias) and node.name))
            if used == "bypassing_append_only" or (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and node.value == "bypassing_append_only"):
                offenders.append(f"{name}: uses bypassing_append_only")
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
                modules += [f"{node.module}.{alias.name}"
                            for alias in node.names]
            for module in modules:
                leaf = module.rsplit(".", 1)[-1]
                if leaf == "conftest" or leaf.startswith("test_"):
                    offenders.append(f"{name}: imports {module}")
    assert offenders == []
