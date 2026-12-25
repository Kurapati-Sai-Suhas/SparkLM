"""
QP-G95 Agent B (GR-156): per-person operator database aliases.

`common/operator_aliases.py` builds every operator alias from a plain env
mapping; `LearnLM/settings.py` calls it. Three layers are tested here:

  1. PURE: alias construction from env dicts (complete, absent, partial,
     invalid role / injection, pooler host, forbidden logins, duplicate
     logins, legacy byte-compatibility, no secret in any error or repr).
  2. SETTINGS: the real `LearnLM.settings` imported in a child process with
     a controlled environment (every operator variable blanked first), so
     the wiring itself is proved without reloading settings in-process.
  3. REAL POSTGRESQL (run on PG 15 and exact 17.11): a NOINHERIT person
     login and a NOLOGIN service role are created; the alias is built by the
     helper, pointed at the local Docker server, and connected:
     (session_user, current_user) == (person, service role), and the person
     alone holds nothing.

No network: nothing here reaches Neon, Judge0 or any provider.
"""

import contextlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections
from django.db.utils import load_backend

from common import operator_aliases as oa
from groups import operator_identity as oi
from groups.management.commands import _preimage_ops as ops

BACKEND_DIR = Path(__file__).resolve().parents[1]          # backend/LearnLM

#: Sentinels: none of these may ever appear in an error, a repr or a str.
SECRET = "G95B-SECRET-pw-7c1e"
HOST = "ep-g95b-sentinel-host.example.invalid"
PERSON = "op_g95b_sentinel_person"

LEGACY_ALIASES = ("remediate", "preimage", "hiddentest", "contract",
                  "boilerplate", "oracle", "approve", "promote", "status")
NEW_ALIASES = ("version", "certify", "educate", "activate")


def personal(alias, **overrides):
    """A complete personal-mode environment for `alias`."""
    names = oa.env_names(alias)
    env = {names["USER"]: f"{PERSON}_{alias}", names["PASSWORD"]: SECRET,
           names["HOST"]: HOST, names["ROLE"]: oa.SERVICE_ROLES[alias]}
    for suffix, value in overrides.items():
        if value is None:
            env.pop(names[suffix], None)
        else:
            env[names[suffix]] = value
    return env


def legacy(alias, **overrides):
    names = oa.env_names(alias)
    env = {names["USER"]: oa.SERVICE_ROLES[alias], names["PASSWORD"]: SECRET,
           names["HOST"]: HOST}
    env.update({names[k]: v for k, v in overrides.items()})
    return env


def assert_no_leak(text):
    for sentinel in (SECRET, HOST, PERSON, "ep-g95b"):
        assert sentinel not in text, sentinel


# ═════════════════════════════════════════════════════════════
# 1. Pure construction
# ═════════════════════════════════════════════════════════════

def test_the_catalogue_names_every_alias_and_its_production_role():
    assert oa.OPERATOR_ALIASES == LEGACY_ALIASES + NEW_ALIASES
    allowed = {
        "remediate": ops.ALLOWED_REMEDIATION_ROLES,
        "preimage": ops.ALLOWED_WRITE_ROLES,
        "hiddentest": ops.ALLOWED_HIDDEN_TEST_ROLES,
        "contract": ops.ALLOWED_CONTRACT_ROLES,
        "boilerplate": ops.ALLOWED_BOILERPLATE_ROLES,
        "oracle": ops.ALLOWED_ORACLE_ROLES,
        "approve": ops.ALLOWED_APPROVAL_ROLES,
        "promote": ops.ALLOWED_PROMOTION_ROLES,
        "status": ops.ALLOWED_STATUS_ROLES,
        "version": ops.ALLOWED_VERSION_ROLES,
        "certify": ops.ALLOWED_CERTIFY_ROLES,
        "educate": ops.ALLOWED_EDUCATIONAL_ROLES,
        "activate": ops.ALLOWED_ACTIVATION_ROLES,
    }
    for alias, role in oa.SERVICE_ROLES.items():
        assert allowed[alias] == frozenset({role}), alias
        assert oa.IDENTIFIER.match(role), role
    assert oa.PERSONAL_ONLY == frozenset(NEW_ALIASES)
    # `reseed` stays undefined (test_qpg86b pins this too), and `default` is
    # never an operator alias.
    assert "reseed" not in oa.SERVICE_ROLES
    assert "default" not in oa.SERVICE_ROLES


def test_every_variable_is_declared_for_the_register():
    # QP-G96 (D96-01): plus the read-only `census` alias, which is not a
    # writer alias (groups/test_qpg96_census_hardening.py).
    expected = {f"{a.upper()}_{s}"
                for a in oa.OPERATOR_ALIASES + ("census", "canary")
                for s in ("USER", "PASSWORD", "HOST", "PORT", "DB", "ROLE",
                          "SSLMODE")}
    assert set(oa.ENVIRONMENT_VARIABLES) == expected
    assert len(oa.ENVIRONMENT_VARIABLES) == len(expected) == 15 * 7
    assert oa.ALL_ALIASES == oa.OPERATOR_ALIASES + ("census", "canary")


@pytest.mark.parametrize("alias", oa.OPERATOR_ALIASES)
@pytest.mark.parametrize("user", [None, "", "   "])
def test_no_user_means_no_alias_and_everything_else_is_ignored(alias, user):
    env = personal(alias, USER=user)
    env[oa.env_names(alias)["PORT"]] = "not-a-port"   # ignored too
    assert oa.build_operator_alias(alias, env) is None
    assert oa.build_operator_aliases(env) == {}


@pytest.mark.parametrize("alias", oa.OPERATOR_ALIASES)
def test_a_complete_personal_configuration(alias):
    entry = oa.build_operator_alias(alias, personal(alias))
    assert dict(entry) == {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "neondb",
        "USER": f"{PERSON}_{alias}",
        "PASSWORD": SECRET,
        "HOST": HOST,
        "PORT": "5432",
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": True,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "TIME_ZONE": None,
        "OPTIONS": {"options": f"-c role={oa.SERVICE_ROLES[alias]}",
                    "sslmode": "require"},
        "TEST": {"MIRROR": "default"},
    }


def test_port_db_and_sslmode_are_honoured_and_validated():
    entry = oa.build_operator_alias("approve", personal(
        "approve", PORT="6543", DB="neondb_branch", SSLMODE="verify-full"))
    assert (entry["PORT"], entry["NAME"], entry["OPTIONS"]["sslmode"]) == (
        "6543", "neondb_branch", "verify-full")
    for bad in ({"PORT": "0"}, {"PORT": "70000"}, {"PORT": "54x"},
                {"SSLMODE": "on"}, {"DB": "neon db"}):
        with pytest.raises(oa.OperatorAliasError) as error:
            oa.build_operator_alias("approve", personal("approve", **bad))
        suffix = next(iter(bad))
        assert f"APPROVE_{suffix}" in str(error.value)


@pytest.mark.parametrize("alias", LEGACY_ALIASES)
def test_legacy_mode_is_byte_identical_to_the_pre_qpg95_settings(alias):
    """No ROLE: exactly the dict settings.py built before QP-G95."""
    upper = alias.upper()
    env = {f"{upper}_USER": oa.SERVICE_ROLES[alias],
           f"{upper}_PASSWORD": SECRET, f"{upper}_HOST": HOST,
           f"{upper}_PORT": "5432", f"{upper}_DB": "neondb"}
    old = {   # the literal shape of the pre-QP-G95 `if os.getenv(...)` block
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env.get(f'{upper}_DB', 'neondb'),
        'USER': env.get(f'{upper}_USER'),
        'PASSWORD': env.get(f'{upper}_PASSWORD', ''),
        'HOST': env.get(f'{upper}_HOST', ''),
        'PORT': env.get(f'{upper}_PORT', '5432'),
        'CONN_MAX_AGE': 0, 'CONN_HEALTH_CHECKS': True,
        'ATOMIC_REQUESTS': False, 'AUTOCOMMIT': True, 'TIME_ZONE': None,
        'OPTIONS': {}, 'TEST': {'MIRROR': 'default'},
    }
    assert dict(oa.build_operator_alias(alias, env)) == old
    # Defaults, as before: no password/host/port/db given.
    minimal = oa.build_operator_alias(alias, {f"{upper}_USER": "svc_login"})
    assert (minimal["PASSWORD"], minimal["HOST"], minimal["PORT"],
            minimal["NAME"], minimal["OPTIONS"]) == ("", "", "5432", "neondb",
                                                     {})


@pytest.mark.parametrize("alias", NEW_ALIASES)
def test_the_new_aliases_refuse_a_shared_service_login(alias):
    with pytest.raises(oa.OperatorAliasError,
                       match=f"{alias.upper()}_ROLE is required") as error:
        oa.build_operator_alias(alias, legacy(alias))
    assert_no_leak(str(error.value))


@pytest.mark.parametrize("missing", ["PASSWORD", "HOST"])
@pytest.mark.parametrize("alias", ["approve", "version", "activate"])
def test_personal_mode_refuses_a_missing_piece(alias, missing):
    with pytest.raises(oa.OperatorAliasError) as error:
        oa.build_operator_alias(alias, personal(alias, **{missing: None}))
    assert f"{alias.upper()}_{missing} is required" in str(error.value)
    with pytest.raises(oa.OperatorAliasError):
        oa.build_operator_alias(alias, personal(alias, **{missing: ""}))


@pytest.mark.parametrize("role", [
    "learnlm_approve_rw -c default_transaction_read_only=off",
    "learnlm_approve_rw\n-c role=postgres",
    "learnlm_approve_rw' OR '1",
    '"learnlm_approve_rw"',
    "learnlm_approve_rw\\",
    "Learnlm_Approve_RW",
    "learnlm-approve-rw",
    "x" * 64,
    "learnlm_promote_rw",           # valid name, wrong function
    "postgres",
])
def test_an_invalid_or_foreign_role_is_refused_before_any_connection(role):
    with pytest.raises(oa.OperatorAliasError, match="APPROVE_ROLE") as error:
        oa.build_operator_alias("approve", personal("approve", ROLE=role))
    text = str(error.value)
    assert role not in text and "-c default" not in text
    assert_no_leak(text)


def test_an_overridden_service_role_is_still_checked():
    env = {"X_USER": "op_x", "X_PASSWORD": SECRET, "X_HOST": HOST,
           "X_ROLE": "svc x"}
    with pytest.raises(oa.OperatorAliasError, match="not a valid role name"):
        oa.build_operator_alias("x", env, service_role="svc x")


@pytest.mark.parametrize("host", [
    "ep-cool-name-123456-pooler.eu-central-1.aws.neon.tech",
    "EP-COOL-NAME-POOLER.aws.neon.tech",
    "ep-a.neon.tech,ep-b-pooler.neon.tech",
    "ep-a.neon.tech ep-b.neon.tech",
])
def test_personal_mode_refuses_a_pooled_or_multiple_host(host):
    with pytest.raises(oa.OperatorAliasError, match="APPROVE_HOST") as error:
        oa.build_operator_alias("approve", personal("approve", HOST=host))
    assert host not in str(error.value)


def test_the_direct_endpoint_is_accepted():
    entry = oa.build_operator_alias("approve", personal(
        "approve", HOST="ep-cool-name-123456.eu-central-1.aws.neon.tech"))
    assert entry["HOST"].endswith("aws.neon.tech")


@pytest.mark.parametrize("user", [
    "learnlm_approve_rw", "learnlm_promote_rw", "learnlm_anything",
    "postgres", "neondb_owner", "Op_Alice", "op alice", "op-alice"])
def test_personal_mode_needs_the_persons_own_login(user):
    with pytest.raises(oa.OperatorAliasError, match="APPROVE_USER"):
        oa.build_operator_alias("approve", personal("approve", USER=user))


@pytest.mark.parametrize("make", [personal, legacy])
def test_the_web_application_login_and_the_owner_are_never_used(make):
    env = make("approve", USER="learnlm_census_ro" if make is legacy
               else "op_census")
    web = env["APPROVE_USER"]
    with pytest.raises(oa.OperatorAliasError, match="forbidden login"):
        oa.build_operator_aliases(env, default_user=web)
    for owner in ("postgres", "neondb_owner"):
        with pytest.raises(oa.OperatorAliasError, match="APPROVE_USER"):
            oa.build_operator_alias("approve", make("approve", USER=owner))


def test_one_personal_login_serves_one_function_only():
    env = {**personal("approve"), **personal("promote")}
    env["PROMOTE_USER"] = env["APPROVE_USER"]
    with pytest.raises(oa.OperatorAliasError,
                       match="APPROVE_USER, PROMOTE_USER name the same") as e:
        oa.build_operator_aliases(env)
    assert_no_leak(str(e.value))


def test_every_problem_in_every_alias_is_reported_at_once():
    env = {**personal("approve", ROLE="bad role"),
           **personal("version", HOST=None), **personal("educate")}
    with pytest.raises(oa.OperatorAliasError) as error:
        oa.build_operator_aliases(env)
    text = str(error.value)
    assert "APPROVE_ROLE" in text and "VERSION_HOST is required" in text
    assert "EDUCATE" not in text
    assert_no_leak(text)


def test_several_aliases_build_together():
    env = {}
    for alias in oa.OPERATOR_ALIASES:
        env.update(personal(alias))
    built = oa.build_operator_aliases(env, default_user="learnlm_census_ro")
    assert tuple(built) == oa.OPERATOR_ALIASES
    for alias, entry in built.items():
        assert entry["OPTIONS"]["options"] == (
            f"-c role={oa.SERVICE_ROLES[alias]}")


@pytest.mark.parametrize("make", [personal, legacy])
def test_no_secret_in_repr_str_or_format(make):
    alias = "oracle"
    entry = oa.build_operator_alias(alias, make(alias, DB="g95b_secret_db"))
    for text in (repr(entry), str(entry), f"{entry}", "%s" % (entry,),
                 repr({alias: entry}), repr([entry])):
        assert_no_leak(text)
        assert "g95b_secret_db" not in text
        assert "PASSWORD=<set>" in text
    import pprint
    assert_no_leak(pprint.pformat({alias: entry}))
    import copy
    clone = copy.deepcopy(entry)
    assert type(clone) is oa.OperatorAliasSettings and clone == entry
    assert_no_leak(repr(clone))


def test_no_secret_in_any_error():
    poisoned = {
        "APPROVE_USER": PERSON, "APPROVE_PASSWORD": SECRET,
        "APPROVE_HOST": HOST + "-pooler", "APPROVE_ROLE": SECRET,
        "APPROVE_PORT": SECRET, "APPROVE_SSLMODE": SECRET,
        "APPROVE_DB": SECRET + " x",
        "VERSION_USER": "learnlm_" + PERSON, "VERSION_PASSWORD": SECRET,
        "VERSION_HOST": HOST,
    }
    with pytest.raises(oa.OperatorAliasError) as error:
        oa.build_operator_aliases(poisoned)
    for text in (str(error.value), repr(error.value),
                 "".join(map(str, error.value.args))):
        assert_no_leak(text)


def test_the_default_alias_is_never_built_or_touched():
    with pytest.raises(oa.OperatorAliasError, match="default"):
        oa.build_operator_alias("default", {"DEFAULT_USER": "x"})
    env = {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": SECRET,
           "POSTGRES_HOST": HOST, "DEFAULT_USER": "op_x",
           "DEFAULT_ROLE": "learnlm_approve_rw", **personal("approve")}
    frozen = dict(env)
    built = oa.build_operator_aliases(env, default_user="u")
    assert set(built) == {"approve"}
    assert env == frozen                      # the mapping is only read


# ═════════════════════════════════════════════════════════════
# 1b. The NON-PRODUCTION canary alias and its preflight
# ═════════════════════════════════════════════════════════════

def canary(**overrides):
    env = {"CANARY_USER": "canary_op", "CANARY_PASSWORD": SECRET,
           "CANARY_HOST": "127.0.0.1", "CANARY_PORT": "5434",
           "CANARY_DB": "learnlm_canary"}
    for suffix, value in overrides.items():
        if value is None:
            env.pop(f"CANARY_{suffix}", None)
        else:
            env[f"CANARY_{suffix}"] = value
    return env


def test_the_production_name_is_pinned_to_the_gates():
    assert oa.PRODUCTION_DATABASE == ops.PRODUCTION_DATABASE == "neondb"
    assert oa.CANARY_ALIAS not in oa.SERVICE_ROLES


def test_no_canary_user_means_no_canary():
    for user in (None, "", "  "):
        env = canary(USER=user, DB="neondb")          # rest ignored
        assert oa.build_canary_alias(env) is None
        assert oa.build_operator_aliases(env) == {}


def test_a_local_canary_is_built_with_an_optional_role():
    entry = oa.build_canary_alias(canary())
    assert dict(entry) == {
        "ENGINE": "django.db.backends.postgresql", "NAME": "learnlm_canary",
        "USER": "canary_op", "PASSWORD": SECRET, "HOST": "127.0.0.1",
        "PORT": "5434", "CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": True,
        "ATOMIC_REQUESTS": False, "AUTOCOMMIT": True, "TIME_ZONE": None,
        "OPTIONS": {}, "TEST": {"MIRROR": "default"}}
    with_role = oa.build_canary_alias(canary(ROLE="learnlm_certify_rw",
                                             SSLMODE="disable"))
    assert with_role["OPTIONS"] == {"options": "-c role=learnlm_certify_rw",
                                    "sslmode": "disable"}
    assert set(oa.build_operator_aliases(canary())) == {"canary"}
    assert_no_leak(repr(entry))


@pytest.mark.parametrize("overrides, variable", [
    ({"DB": "neondb"}, "CANARY_DB"),
    ({"DB": "NeonDB"}, "CANARY_DB"),
    ({"DB": None}, "CANARY_DB is required"),
    ({"HOST": "ep-cool-name-123456.eu-central-1.aws.neon.tech"},
     "CANARY_HOST"),
    ({"HOST": "ep-branch-99.us-east-2.aws.NEON.TECH", "DB": "canary_db"},
     "CANARY_HOST"),
    ({"HOST": None}, "CANARY_HOST"),
    ({"HOST": "127.0.0.1,ep-x.neon.tech"}, "CANARY_HOST"),
    ({"PASSWORD": None}, "CANARY_PASSWORD is required"),
    ({"USER": "neondb_owner"}, "CANARY_USER"),
    ({"ROLE": "learnlm_certify_rw -c x=y"}, "CANARY_ROLE"),
    ({"PORT": "x"}, "CANARY_PORT"),
    ({"SSLMODE": "on"}, "CANARY_SSLMODE"),
])
def test_the_canary_refuses_to_exist_if_it_could_be_production(
        overrides, variable):
    env = canary(**overrides)
    with pytest.raises(oa.OperatorAliasError) as error:
        oa.build_operator_aliases(env)
    text = str(error.value)
    assert variable in text and "non-production alias 'canary'" in text
    assert_no_leak(text)
    assert "ep-cool-name" not in text and "ep-branch" not in text


def _dbs(default=None, canary_entry=None):
    dbs = {}
    if default is not None:
        dbs["default"] = default
    if canary_entry is not None:
        dbs["canary"] = canary_entry
    return dbs


LOCAL = {"HOST": "127.0.0.1", "PORT": "5434", "NAME": "learnlm_canary",
         "USER": "postgres", "PASSWORD": SECRET}


def test_the_preflight_accepts_default_and_canary_on_one_local_database():
    entry = oa.build_canary_alias(canary())
    assert oa.assert_non_production(_dbs(dict(LOCAL), entry)) is None
    # Host case and an int port do not matter.
    assert oa.assert_non_production(_dbs(
        {**LOCAL, "PORT": 5434}, {**entry, "HOST": "127.0.0.1"})) is None


@pytest.mark.parametrize("default, canary_entry, needle", [
    ({**LOCAL, "NAME": "neondb", "HOST": HOST}, dict(LOCAL), "'default'"),
    ({**LOCAL, "HOST": "ep-x.neon.tech", "NAME": "learnlm_canary"},
     dict(LOCAL), "Neon"),
    ({**LOCAL, "HOST": ""}, dict(LOCAL), "host is empty"),
    (dict(LOCAL), {**LOCAL, "NAME": "neondb"}, "'canary'"),
    (None, dict(LOCAL), "alias 'default' is not configured"),
    (dict(LOCAL), None, "alias 'canary' is not configured"),
    ({**LOCAL, "NAME": "learnlm_other"}, dict(LOCAL), "different databases"),
    ({**LOCAL, "PORT": "5432"}, dict(LOCAL), "different databases"),
])
def test_the_preflight_refuses_production_or_a_split_target(
        default, canary_entry, needle):
    with pytest.raises(oa.OperatorAliasError, match="preflight refused") as e:
        oa.assert_non_production(_dbs(default, canary_entry))
    text = str(e.value)
    assert needle in text
    assert_no_leak(text)
    assert "learnlm_other" not in text and "ep-x" not in text


# ═════════════════════════════════════════════════════════════
# 2. The real settings module, in a child process
# ═════════════════════════════════════════════════════════════

_PROBE = r"""
import json, os
os.environ["DJANGO_SETTINGS_MODULE"] = "LearnLM.settings"
try:
    from LearnLM import settings as s
except Exception as error:   # report the type and text; the test checks it
    print(json.dumps({"error": type(error).__name__, "text": str(error)}))
    raise SystemExit(0)
dbs = s.DATABASES
from common.operator_aliases import assert_non_production
try:
    assert_non_production(dbs)
    preflight = "ok"
except Exception as error:
    preflight = str(error)
default = {k: v for k, v in dbs["default"].items() if k != "PASSWORD"}
print(json.dumps({
    "aliases": sorted(dbs),
    "default": default,
    "default_password_is_local": dbs["default"]["PASSWORD"]
        == os.environ["POSTGRES_PASSWORD"],
    "options": {a: dbs[a]["OPTIONS"] for a in dbs if a != "default"},
    "users": {a: dbs[a]["USER"] for a in dbs if a != "default"},
    "secret_in_repr": os.environ.get("G95B_SENTINEL", "") in repr(dbs),
    "preflight": preflight,
}, default=str))
"""


def load_settings(extra):
    env = dict(os.environ)
    for name in oa.ENVIRONMENT_VARIABLES:      # blank: .env cannot refill
        env[name] = ""
    env.update({"DJANGO_DEBUG": "true", "SENTRY_DSN": "",
                "G95B_SENTINEL": SECRET})
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD",
                 "POSTGRES_HOST", "POSTGRES_PORT"):
        assert env.get(name) is not None, name   # pytest's local redirect
    env.update(extra)
    result = subprocess.run([sys.executable, "-c", _PROBE],
                            cwd=BACKEND_DIR, env=env, capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_settings_without_operator_variables_define_no_operator_alias():
    loaded = load_settings({})
    assert loaded["aliases"] == ["default"]


def test_settings_build_personal_aliases_and_leave_default_untouched():
    baseline = load_settings({})
    extra = {**personal("approve"), **personal("version"),
             **legacy("oracle")}
    loaded = load_settings(extra)
    assert loaded["aliases"] == ["approve", "default", "oracle", "version"]
    assert loaded["options"] == {
        "approve": {"options": "-c role=learnlm_approve_rw",
                    "sslmode": "require"},
        "version": {"options": "-c role=learnlm_version_rw",
                    "sslmode": "require"},
        "oracle": {},
    }
    assert loaded["users"]["approve"] == f"{PERSON}_approve"
    # The web application's connection is exactly what it was.
    assert loaded["default"] == baseline["default"]
    assert loaded["default_password_is_local"] is True
    assert loaded["default"]["OPTIONS"] == {"pool": {
        "min_size": 2, "max_size": 10, "timeout": 10, "max_idle": 300,
        "max_lifetime": 1800}}
    assert loaded["secret_in_repr"] is False


@pytest.mark.parametrize("extra, names", [
    ({"VERSION_USER": PERSON, "VERSION_PASSWORD": SECRET,
      "VERSION_HOST": HOST}, ["VERSION_ROLE is required"]),
    ({**personal("approve", HOST="ep-x-pooler.neon.tech")}, ["APPROVE_HOST"]),
    ({**personal("certify", ROLE="learnlm_certify_rw -c x=y")},
     ["CERTIFY_ROLE"]),
    ({**personal("educate", PASSWORD=None)}, ["EDUCATE_PASSWORD"]),
    ({"STATUS_USER": "postgres"}, ["STATUS_USER"]),
    (canary(DB="neondb"), ["CANARY_DB"]),
    (canary(HOST="ep-x-123.eu-central-1.aws.neon.tech"), ["CANARY_HOST"]),
])
def test_settings_refuse_to_load_a_partial_or_invalid_configuration(
        extra, names):
    loaded = load_settings(extra)
    assert loaded.get("error") == "OperatorAliasError", loaded
    for name in names:
        assert name in loaded["text"]
    assert_no_leak(loaded["text"])


def test_settings_canary_and_preflight_follow_the_default_alias():
    """The canary shell must point POSTGRES_* (default) at the canary
    database too: operator lookup reads through `default`."""
    default_target = {
        "CANARY_HOST": os.environ["POSTGRES_HOST"],
        "CANARY_PORT": os.environ["POSTGRES_PORT"],
        "CANARY_DB": os.environ["POSTGRES_DB"]}
    same = load_settings({**canary(), **default_target})
    assert "canary" in same["aliases"]
    assert same["preflight"] == "ok"
    split = load_settings(canary())       # default still elsewhere
    assert "canary" in split["aliases"]
    assert "different databases" in split["preflight"]
    no_canary = load_settings({})
    assert "alias 'canary' is not configured" in no_canary["preflight"]
    for loaded in (same, split, no_canary):
        assert_no_leak(loaded["preflight"])


def test_settings_build_operator_aliases_through_the_helper_only():
    source = (BACKEND_DIR / "LearnLM" / "settings.py").read_text(
        encoding="utf-8")
    assert "build_operator_aliases(" in source
    for alias in oa.OPERATOR_ALIASES:
        assert f'os.getenv("{alias.upper()}_USER")' not in source, alias
        assert f"DATABASES['{alias}']" not in source, alias
    assert "SPARKLM_OPERATOR_IDENTITY" not in source


# ═════════════════════════════════════════════════════════════
# 3. Real PostgreSQL: the alias the helper builds, connected
# ═════════════════════════════════════════════════════════════

PG_PASSWORD = "g95b-local-test-only"          # throwaway, local clusters only


def _execute(sql):
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        cursor.execute(sql)


def _local_env(alias, person, *, role=None):
    """`<A>_*` pointing the helper at the local Docker test database."""
    default = connections[DEFAULT_DB_ALIAS].settings_dict
    names = oa.env_names(alias)
    env = {names["USER"]: person, names["PASSWORD"]: PG_PASSWORD,
           names["HOST"]: default["HOST"] or "127.0.0.1",
           names["PORT"]: str(default["PORT"] or "5432"),
           names["DB"]: default["NAME"],
           names["SSLMODE"]: "disable"}     # local Docker has no TLS
    if role:
        env[names["ROLE"]] = role
    return env


@contextlib.contextmanager
def registered(alias, settings_dict):
    """Register the helper-built settings as a live connection alias."""
    backend = load_backend(settings_dict["ENGINE"])
    wrapper = backend.DatabaseWrapper(settings_dict, alias)
    setattr(connections._connections, alias, wrapper)
    try:
        yield wrapper
    finally:
        wrapper.close()
        delattr(connections._connections, alias)


@contextlib.contextmanager
def roles(grants):
    """A NOLOGIN service role holding `grants` and a NOINHERIT person login
    that is a member of it and holds nothing of its own."""
    suffix = uuid.uuid4().hex[:8]
    service, person = f"g95b_svc_{suffix}", f"g95b_op_{suffix}"
    _execute(f'CREATE ROLE "{service}" NOLOGIN NOSUPERUSER NOCREATEDB '
             f'NOCREATEROLE NOREPLICATION NOBYPASSRLS')
    _execute(f'CREATE ROLE "{person}" LOGIN PASSWORD \'{PG_PASSWORD}\' '
             f'NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
             f'NOBYPASSRLS NOINHERIT')
    try:
        database = connections[DEFAULT_DB_ALIAS].settings_dict["NAME"]
        for grant in grants:
            _execute(grant.replace("{database}", database)
                     .replace("{role}", f'"{service}"'))
        _execute(f'GRANT "{service}" TO "{person}"')
        yield service, person
    finally:
        for role in (person, service):
            _execute(f'DROP OWNED BY "{role}"')
            _execute(f'DROP ROLE "{role}"')


def _query(alias, sql):
    with connections[alias].cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchone()


@pytest.mark.django_db(transaction=True)
def test_the_built_alias_connects_as_the_person_assuming_the_service_role():
    with roles(ops.EDUCATIONAL_ROLE_GRANTS) as (service, person):
        env = _local_env("educate", person, role=service)
        built = oa.build_operator_aliases(
            env, default_user="postgres", service_roles={"educate": service})
        entry = built["educate"]
        assert entry["OPTIONS"] == {"options": f"-c role={service}",
                                    "sslmode": "disable"}
        alias = f"g95b_educate_{uuid.uuid4().hex[:6]}"
        with registered(alias, entry):
            assert _query(alias, "SELECT session_user, current_user") == (
                person, service)
            assert oi.connected_login(alias) == {
                "session_user": person, "current_user": service,
                "authenticated": person, "superuser": False}
            assert _query(alias, "SELECT usename FROM pg_stat_activity "
                                 "WHERE pid = pg_backend_pid()") == (person,)
            assert _query(alias, "SELECT rolinherit FROM pg_roles WHERE "
                                 "rolname = session_user") == (False,)
            # The service role's privilege is effective from statement one.
            assert _query(alias, "SELECT count(*) FROM "
                                 "groups_educationalreview") == (0,)
            print(f"\nserver_version="
                  f"{_query(alias, 'SHOW server_version')[0]}")


@pytest.mark.django_db(transaction=True)
def test_the_person_alone_holds_nothing():
    with roles(ops.EDUCATIONAL_ROLE_GRANTS) as (service, person):
        # No ROLE: the helper's legacy mode connects as the login itself.
        entry = oa.build_operator_alias(
            "approve", _local_env("approve", person),
            forbidden_logins={"postgres"})
        assert entry["OPTIONS"] == {"sslmode": "disable"}
        alias = f"g95b_alone_{uuid.uuid4().hex[:6]}"
        with registered(alias, entry):
            assert _query(alias, "SELECT session_user, current_user") == (
                person, person)
            with pytest.raises(DatabaseError, match="permission denied"):
                _query(alias, "SELECT count(*) FROM groups_educationalreview")
        with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
            cursor.execute(
                "SELECT has_table_privilege(%s, 'groups_educationalreview', "
                "'SELECT'), has_table_privilege(%s, "
                "'groups_educationalreview', 'SELECT')", [person, service])
            assert cursor.fetchone() == (False, True)


@pytest.mark.django_db(transaction=True)
def test_a_local_canary_connects_and_passes_the_preflight():
    with roles(ops.CERTIFY_ROLE_GRANTS) as (service, person):
        env = _local_env("canary", person, role=service)
        entry = oa.build_operator_aliases(env)["canary"]
        default = connections[DEFAULT_DB_ALIAS].settings_dict
        assert oa.assert_non_production(
            {"default": default, "canary": entry}) is None
        alias = f"g95b_canary_{uuid.uuid4().hex[:6]}"
        with registered(alias, entry):
            assert _query(alias, "SELECT session_user, current_user, "
                                 "current_database()") == (
                person, service, default["NAME"])


@pytest.mark.django_db(transaction=True)
def test_a_role_the_person_does_not_hold_fails_loudly_at_connect():
    with roles(ops.EDUCATIONAL_ROLE_GRANTS) as (_service, person):
        with roles(ops.EDUCATIONAL_ROLE_GRANTS) as (other_service, _other):
            entry = oa.build_operator_alias(
                "educate", _local_env("educate", person, role=other_service),
                service_role=other_service)
            alias = f"g95b_foreign_{uuid.uuid4().hex[:6]}"
            with registered(alias, entry):
                with pytest.raises(DatabaseError) as error:
                    _query(alias, "SELECT 1")
                assert "permission denied" in str(error.value)
                assert PG_PASSWORD not in str(error.value)
