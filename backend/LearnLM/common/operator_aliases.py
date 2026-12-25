"""
Operator database aliases (GR-156, QP-G95).

`LearnLM/settings.py` calls `build_operator_aliases(os.environ, ...)` and adds
what it returns to `DATABASES`. This module is pure: it reads only the mapping
it is given, opens no connection and needs no Django setup, so every rule
below is unit-tested from plain dicts (`groups/test_qpg95_operator_aliases.py`).

Each operator alias `<a>` (e.g. `approve`) reads `<A>_USER`, `<A>_PASSWORD`,
`<A>_HOST`, `<A>_PORT`, `<A>_DB`, `<A>_ROLE` and `<A>_SSLMODE`.

  * `<A>_USER` empty or unset: the alias does NOT exist and the other `<A>_*`
    variables are ignored. `--alias <a>` then fails loudly with "connection
    doesn't exist"; nothing falls back to `default`. (Unchanged contract: the
    test plugin and the local rehearsal script blank only the USER variable.)

  * PERSONAL mode, `<A>_ROLE` set (docs/OPERATOR_IDENTITY.md §4): the person's
    own NOINHERIT login connects to the DIRECT endpoint and assumes the NOLOGIN
    service role at startup with `OPTIONS={'options': '-c role=<role>'}`.
    `session_user` is the person, `current_user` the service role. Required:
    USER, PASSWORD, HOST; ROLE must be exactly this alias's service role.

  * LEGACY mode, `<A>_ROLE` unset: the pre-QP-G95 shared service-role login,
    byte-for-byte the old settings dict (rollback path while identity
    enforcement is off, OPERATOR_IDENTITY.md §4.7). Not offered for the four
    QP-G95 aliases (`version`, `certify`, `educate`, `activate`): their service
    roles are created NOLOGIN, so they exist only in personal mode.

  * `census` (CENSUS_*, QP-G96 D96-01): the explicit READ-ONLY alias for
    the GR-97 historical census, built with the operator-alias rules above
    and the service role `learnlm_census_ro`. Not a writer alias.

  * `canary` (CANARY_*): an explicit NON-PRODUCTION alias for the Judge0
    canary. It refuses to exist if it could point at production (database
    `neondb`, any neon.tech host, empty host). `assert_non_production()` is
    the canary preflight: `default` and `canary` must both be non-production
    and the same database, because operator lookup reads through `default`.

Any present-but-invalid configuration raises `OperatorAliasError`
(ImproperlyConfigured) when settings load: fail closed. Error text names the
alias and the VARIABLE, never a value: no password, user, host or connection
string is ever echoed. The settings dicts returned have a redacted `repr`.
"""

import re

from django.core.exceptions import ImproperlyConfigured

#: Every operator alias, and the ONE service role each may assume. The names
#: match the production allow-lists in
#: groups/management/commands/_preimage_ops.py (ALLOWED_*_ROLES); a test pins
#: the two together.
SERVICE_ROLES = {
    "remediate": "learnlm_remediate_rw",
    "preimage": "learnlm_preimage_rw",
    "hiddentest": "learnlm_hidden_test_rw",
    "contract": "learnlm_contract_rw",
    "boilerplate": "learnlm_boilerplate_rw",
    "oracle": "learnlm_oracle_rw",
    "approve": "learnlm_approve_rw",
    "promote": "learnlm_promote_rw",
    "status": "learnlm_status_rw",
    # QP-G95 (GR-156): new, personal mode only.
    "version": "learnlm_version_rw",
    "certify": "learnlm_certify_rw",
    "educate": "learnlm_educate_rw",
    "activate": "learnlm_activate_rw",
}

OPERATOR_ALIASES = tuple(SERVICE_ROLES)

#: Aliases whose service role is NOLOGIN from creation: no legacy mode.
PERSONAL_ONLY = frozenset({"version", "certify", "educate", "activate"})

SUFFIXES = ("USER", "PASSWORD", "HOST", "PORT", "DB", "ROLE", "SSLMODE")

#: The explicit NON-PRODUCTION alias for the Judge0 canary (QP-G95 lead
#: addition). Built from CANARY_*; it refuses to exist if it would point at
#: production (see build_canary_alias / assert_non_production).
CANARY_ALIAS = "canary"

#: The explicit READ-ONLY alias for the GR-97 historical census (QP-G96,
#: D96-01). Built from CENSUS_* with exactly the operator-alias rules
#: (personal NOINHERIT login assuming the service role, or the legacy shared
#: login; fail closed; names only in errors). It is NOT a writer alias: it is
#: kept out of SERVICE_ROLES/OPERATOR_ALIASES, whose production allow-lists
#: and identity tooling cover the thirteen writer functions. The census
#: command refuses `--alias default` on production and checks the role's
#: privileges itself (groups/census_gates.py).
CENSUS_ALIAS = "census"
CENSUS_SERVICE_ROLE = "learnlm_census_ro"

#: Every alias this module can add to DATABASES.
ALL_ALIASES = OPERATOR_ALIASES + (CENSUS_ALIAS, CANARY_ALIAS)

#: Declared for the configuration register (docs/FEATURE_FLAGS.md), as
#: common.execution_config does: the mapping read IS the read.
ENVIRONMENT_VARIABLES = tuple(f"{alias.upper()}_{suffix}"
                              for alias in ALL_ALIASES
                              for suffix in SUFFIXES)

#: The production database name (pinned by a test to
#: _preimage_ops.PRODUCTION_DATABASE, which cannot be imported here: settings
#: load before the app registry). Production is hosted on Neon.
PRODUCTION_DATABASE = "neondb"
PRODUCTION_HOST_MARKER = "neon.tech"

DEFAULT_DB = "neondb"
DEFAULT_PORT = "5432"
#: Personal mode sends a person's password: TLS is required unless the
#: operator explicitly sets another mode (local rehearsal uses `disable`).
PERSONAL_DEFAULT_SSLMODE = "require"
SSLMODES = frozenset({"disable", "allow", "prefer", "require",
                      "verify-ca", "verify-full"})

#: A PostgreSQL role name usable unquoted. The only characters that can reach
#: the server inside `-c role=<role>`: no space, quote, backslash or `-c`.
IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}\Z")

#: Logins no operator alias may use, whatever the mode: the cluster owner
#: (superuser locally, `neondb_owner` on Neon). The web application's own
#: login (`default` USER) is added by the caller.
FORBIDDEN_LOGINS = frozenset({"postgres", "neondb_owner"})

#: Neon's pooled endpoint carries this in its host name. PgBouncer in
#: transaction mode is NOT verified to pass the `options` startup parameter
#: (OPERATOR_IDENTITY.md §4.2), so personal mode refuses it.
POOLER_MARKER = "-pooler"

_REDACTED_KEYS = frozenset({"PASSWORD", "USER", "HOST", "NAME"})


class OperatorAliasError(ImproperlyConfigured):
    """Invalid operator alias configuration. Its text never holds a value."""


class OperatorAliasSettings(dict):
    """A DATABASES entry whose repr/str never show credentials or endpoint."""

    def __repr__(self):
        shown = []
        for key in sorted(self):
            if key in _REDACTED_KEYS:
                shown.append(f"{key}=<{'set' if self[key] else 'unset'}>")
            elif key in ("ENGINE", "PORT", "OPTIONS"):
                shown.append(f"{key}={self[key]!r}")
        return f"OperatorAliasSettings({', '.join(shown)})"

    __str__ = __repr__


def env_names(alias):
    """The `<A>_*` variable names of `alias`, by suffix."""
    return {suffix: f"{alias.upper()}_{suffix}" for suffix in SUFFIXES}


def _read(env, name):
    value = env.get(name)
    return value.strip() if isinstance(value, str) else ""


def _base(user, password, host, port, database, options):
    return OperatorAliasSettings({
        "ENGINE": "django.db.backends.postgresql",
        "NAME": database,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        # No pool: these aliases serve short operator commands, not requests.
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": True,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "TIME_ZONE": None,
        "OPTIONS": options,
        "TEST": {"MIRROR": "default"},
    })


def _valid_port(port):
    return port.isdigit() and 1 <= int(port) <= 65535


def build_operator_alias(alias, env, *, service_role=None,
                         forbidden_logins=frozenset()):
    """
    The DATABASES entry for `alias` from `env`, or None when `<A>_USER` is
    empty/unset. Raises OperatorAliasError (listing every problem, names
    only) when the configuration is present but partial or invalid.

    `service_role` overrides the production role (tests point it at a local
    throwaway role); it is still checked against IDENTIFIER.
    """
    if alias == "default":
        raise OperatorAliasError("the default alias is never built here.")
    if alias not in SERVICE_ROLES and service_role is None:
        raise OperatorAliasError(
            f"'{alias}' is not an operator alias (GR-156).")
    expected_role = service_role or SERVICE_ROLES[alias]
    names = env_names(alias)
    user = _read(env, names["USER"])
    if not user:
        return None

    # The raw password is used as given (only emptiness is tested).
    raw_password = env.get(names["PASSWORD"])
    password = raw_password if isinstance(raw_password, str) else ""
    host = _read(env, names["HOST"])
    port = _read(env, names["PORT"]) or DEFAULT_PORT
    database = _read(env, names["DB"]) or DEFAULT_DB
    role = _read(env, names["ROLE"])
    sslmode = _read(env, names["SSLMODE"])

    problems = []
    forbidden = FORBIDDEN_LOGINS | {f for f in forbidden_logins if f}
    if user in forbidden:
        problems.append(
            f"{names['USER']} names a forbidden login (the cluster owner or "
            f"the web application's own login).")
    if any(ch.isspace() for ch in user) or len(user) > 63:
        problems.append(f"{names['USER']} is not a valid login name.")
    if not _valid_port(port):
        problems.append(f"{names['PORT']} must be a port number 1-65535.")
    if any(ch.isspace() for ch in database):
        problems.append(f"{names['DB']} is not a valid database name.")
    if sslmode and sslmode not in SSLMODES:
        problems.append(f"{names['SSLMODE']} must be one of "
                        f"{', '.join(sorted(SSLMODES))}.")

    if not role:
        # LEGACY: the shared service-role login, exactly as before QP-G95.
        if alias in PERSONAL_ONLY:
            problems.append(
                f"{names['ROLE']} is required: the '{alias}' alias connects "
                f"only as a personal login assuming {expected_role} "
                f"(OPERATOR_IDENTITY.md §4).")
        if problems:
            raise OperatorAliasError(_message(alias, problems))
        options = {"sslmode": sslmode} if sslmode else {}
        return _base(user, password, host, port, database, options)

    # PERSONAL mode.
    if not IDENTIFIER.match(expected_role):
        problems.append(f"the service role for '{alias}' is not a valid "
                        f"role name.")
    if not IDENTIFIER.match(role):
        problems.append(f"{names['ROLE']} is not a valid role name "
                        f"(lowercase letters, digits, underscore).")
    elif role != expected_role:
        problems.append(f"{names['ROLE']} must be {expected_role}.")
    if not IDENTIFIER.match(user):
        problems.append(f"{names['USER']} must be a personal login name "
                        f"(lowercase letters, digits, underscore).")
    elif (user == role or user == expected_role
          or user in SERVICE_ROLES.values() or user.startswith("learnlm_")):
        problems.append(f"{names['USER']} names a service role; personal mode "
                        f"needs the person's own login.")
    if not password:
        problems.append(f"{names['PASSWORD']} is required in personal mode "
                        f"(no shared or ambient password is used).")
    if not host:
        problems.append(f"{names['HOST']} is required in personal mode "
                        f"(the direct, non-pooled endpoint).")
    elif "," in host or any(ch.isspace() for ch in host):
        problems.append(f"{names['HOST']} must name exactly one host.")
    elif POOLER_MARKER in host.lower():
        problems.append(f"{names['HOST']} is a pooled ('-pooler') endpoint; "
                        f"use the direct endpoint (OPERATOR_IDENTITY.md "
                        f"§4.2).")
    if problems:
        raise OperatorAliasError(_message(alias, problems))
    options = {"options": f"-c role={role}",
               "sslmode": sslmode or PERSONAL_DEFAULT_SSLMODE}
    return _base(user, password, host, port, database, options)


def _message(alias, problems):
    return (f"operator alias '{alias}' refused (GR-156): "
            + " ".join(problems))


def _production_reasons(label, host, database):
    """Why a (host, database) target may be production. Names, no values."""
    reasons = []
    if (database or "").strip().lower() == PRODUCTION_DATABASE:
        reasons.append(f"{label} database name is the production database "
                       f"name ({PRODUCTION_DATABASE}).")
    if PRODUCTION_HOST_MARKER in (host or "").lower():
        reasons.append(f"{label} host is a Neon ({PRODUCTION_HOST_MARKER}) "
                       f"endpoint; production is hosted there and a branch "
                       f"cannot be told apart by name.")
    if not (host or "").strip():
        reasons.append(f"{label} host is empty (libpq would take PGHOST "
                       f"from the environment).")
    return reasons


def looks_like_production(host, database):
    """True when (host, database) could be production: the production
    database name or a Neon host. Unlike `_production_reasons` an empty host
    is NOT treated as production here (a local socket is not Neon). Used by
    the census to refuse `--alias default` before connecting (F-04)."""
    return ((database or "").strip().lower() == PRODUCTION_DATABASE
            or PRODUCTION_HOST_MARKER in (host or "").lower())


def build_census_alias(env, *, forbidden_logins=frozenset()):
    """
    The read-only `census` entry from CENSUS_*, or None when CENSUS_USER is
    empty/unset. Same construction and refusals as an operator alias
    (`build_operator_alias`), with the service role `learnlm_census_ro`:
    personal mode (CENSUS_ROLE set) needs the person's own login, a
    password and the direct endpoint; legacy mode is the shared census
    login. The web application's own login is refused (`forbidden_logins`).
    """
    return build_operator_alias(CENSUS_ALIAS, env,
                                service_role=CENSUS_SERVICE_ROLE,
                                forbidden_logins=forbidden_logins)


def build_canary_alias(env):
    """
    The NON-PRODUCTION `canary` entry from CANARY_*, or None when CANARY_USER
    is empty/unset. Refuses (OperatorAliasError, names only) unless USER,
    PASSWORD, HOST and DB are all explicit and the target is not production:
    the database name must not be `neondb` and the host must not be a
    neon.tech endpoint. There is no DB default: the old default is
    production's name. CANARY_ROLE is optional (any valid role name).
    """
    names = env_names(CANARY_ALIAS)
    user = _read(env, names["USER"])
    if not user:
        return None
    raw_password = env.get(names["PASSWORD"])
    password = raw_password if isinstance(raw_password, str) else ""
    host = _read(env, names["HOST"])
    port = _read(env, names["PORT"]) or DEFAULT_PORT
    database = _read(env, names["DB"])
    role = _read(env, names["ROLE"])
    sslmode = _read(env, names["SSLMODE"])

    problems = []
    if not database:
        problems.append(f"{names['DB']} is required (there is no default: "
                        f"the usual default is the production name).")
    elif any(ch.isspace() for ch in database):
        problems.append(f"{names['DB']} is not a valid database name.")
    if not password:
        problems.append(f"{names['PASSWORD']} is required.")
    if host and ("," in host or any(ch.isspace() for ch in host)):
        problems.append(f"{names['HOST']} must name exactly one host.")
    problems.extend(_production_reasons(
        f"{names['HOST']}/{names['DB']}: the canary", host, database))
    if user == "neondb_owner" or any(ch.isspace() for ch in user):
        problems.append(f"{names['USER']} is not an allowed login.")
    if not _valid_port(port):
        problems.append(f"{names['PORT']} must be a port number 1-65535.")
    if sslmode and sslmode not in SSLMODES:
        problems.append(f"{names['SSLMODE']} must be one of "
                        f"{', '.join(sorted(SSLMODES))}.")
    if role and not IDENTIFIER.match(role):
        problems.append(f"{names['ROLE']} is not a valid role name "
                        f"(lowercase letters, digits, underscore).")
    if problems:
        raise OperatorAliasError(
            f"non-production alias '{CANARY_ALIAS}' refused (QP-G95): "
            + " ".join(problems))
    options = {}
    if role:
        options["options"] = f"-c role={role}"
    if sslmode:
        options["sslmode"] = sslmode
    return _base(user, password, host, port, database, options)


def assert_non_production(databases, aliases=("default", CANARY_ALIAS)):
    """
    Canary preflight: refuse unless every alias in `aliases` exists in
    `databases` (a DATABASES-like mapping), none can be production, and they
    all name the SAME database (host, port, name). The second rule matters
    because operator lookup (`_question_trust.resolve_operator`) reads the
    user table through `default`, so a canary whose `default` still points
    at production would resolve operators there. Raises OperatorAliasError
    naming aliases and reasons only; returns None when safe.
    """
    problems, targets = [], {}
    for alias in aliases:
        entry = databases.get(alias)
        if not entry:
            problems.append(f"alias '{alias}' is not configured.")
            continue
        host = str(entry.get("HOST") or "")
        name = str(entry.get("NAME") or "")
        port = str(entry.get("PORT") or DEFAULT_PORT)
        problems.extend(_production_reasons(f"alias '{alias}'", host, name))
        targets[alias] = (host.strip().lower(), port.strip(), name.strip())
    if len(set(targets.values())) > 1:
        problems.append(
            f"aliases {', '.join(sorted(targets))} point at different "
            f"databases; point POSTGRES_* (default) at the canary database "
            f"in this shell, or operator lookup reads another database.")
    if problems:
        raise OperatorAliasError(
            "non-production preflight refused (QP-G95): " + " ".join(problems))


def build_operator_aliases(env, *, default_user=None, service_roles=None):
    """
    Every configured operator alias from `env`, as {alias: settings}.

    `default_user` is the web application's login (DATABASES['default']
    ['USER']); no operator alias may use it. `service_roles` overrides
    SERVICE_ROLES (tests only). Every problem across all aliases is reported
    in one OperatorAliasError, so an operator fixes the whole file at once.
    One personal login may serve only one alias (one login per person per
    function, OPERATOR_IDENTITY.md §4.3). The read-only `census` alias
    (CENSUS_*, QP-G96) and the NON-PRODUCTION `canary` alias (CANARY_*) are
    built too, unless `service_roles` is overridden.
    """
    roles = SERVICE_ROLES if service_roles is None else service_roles
    built, problems = {}, []
    forbidden = frozenset({default_user}) if default_user else frozenset()
    for alias, role in roles.items():
        try:
            entry = build_operator_alias(alias, env, service_role=role,
                                         forbidden_logins=forbidden)
        except OperatorAliasError as error:
            problems.append(str(error))
            continue
        if entry is not None:
            built[alias] = entry
    if service_roles is None:
        try:
            census = build_census_alias(env, forbidden_logins=forbidden)
        except OperatorAliasError as error:
            problems.append(str(error))
        else:
            if census is not None:
                built[CENSUS_ALIAS] = census
        try:
            canary = build_canary_alias(env)
        except OperatorAliasError as error:
            problems.append(str(error))
        else:
            if canary is not None:
                built[CANARY_ALIAS] = canary
    personal = {}
    for alias, entry in built.items():
        if alias != CANARY_ALIAS and "options" in entry["OPTIONS"]:
            personal.setdefault(entry["USER"], []).append(alias)
    for aliases in personal.values():
        if len(aliases) > 1:
            names = ", ".join(env_names(a)["USER"] for a in sorted(aliases))
            problems.append(
                f"operator aliases {', '.join(sorted(aliases))} refused "
                f"(GR-156): {names} name the same personal login; use one "
                f"login per function.")
    if problems:
        raise OperatorAliasError("\n".join(problems))
    return built
