"""
Operator identity (GR-106, QP-G90): WHO is running an operator command.

Before QP-G90 the acting operator was whatever `--operator USERNAME` said.
`resolve_operator` checked only that the account exists, is active and is
staff, so one person could record a review as one staff account and approve
as another: the four-eyes rule proved two different RECORDED accounts, not two
people.

This module binds the named staff account to the authenticated DATABASE LOGIN
of the very connection the command writes through.

Why `session_user`, and what it does NOT prove
----------------------------------------------
Operator commands write through per-function aliases (`preimage`,
`remediate`, approval, promotion, ...) whose production roles
(`learnlm_approve_rw`, ...) are SHARED service roles: anyone holding that
role's password is that role. `current_user` therefore names a privilege set,
never a person, and is not used here.

`session_user` is the role that AUTHENTICATED the connection. Observed on
PostgreSQL 17.11 (QP-G90):
  * `SET ROLE` changes `current_user` but never `session_user`, so a person
    can log in as their own role and assume the shared service role's
    privileges (`options='-c role=learnlm_approve_rw'`) while staying
    identifiable;
  * a non-superuser cannot `SET SESSION AUTHORIZATION`;
  * a SUPERUSER can, and then `session_user` reports the assumed role — but
    `pg_stat_activity.usename` keeps the authenticated login, so the two
    disagree and the connection is refused here.
A login role identifies a human only if exactly one human holds its
credentials. That is an operational fact the database cannot see: this module
refuses every role it KNOWS to be shared (the service roles, the application
role, superusers) and every role without an explicit, active mapping, and the
mapping itself must only ever be created for a personal login.

Enforcement
-----------
Decided by the database: the owner-written `groups_operatoridentitypolicy`
row (migration 0062). SPARKLM_OPERATOR_IDENTITY=enforce can only turn it ON
for one command. While enforced, the 0062 triggers ALSO refuse, server-side,
any evidence row whose actor is not the staff account mapped to the login.
Production has no personal roles yet; enforcing there before they exist
would refuse every operator command. Activation is an owner decision (see docs/OPERATOR_IDENTITY.md).
With enforcement on, a missing, unknown, shared, superuser, impersonated,
unmapped, revoked or mismatched identity is refused before anything is written.
"""
import os

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connections

ENV_FLAG = "SPARKLM_OPERATOR_IDENTITY"
ENFORCE = "enforce"

#: Roles that are never a person, whatever a mapping says. The service roles
#: come from `_preimage_ops` (imported lazily: that module imports this one's
#: callers).
ALWAYS_SHARED = frozenset({"postgres", "neondb_owner", "cloud_admin"})


class Proof:
    """What `verify` established: this login is this staff account."""

    __slots__ = ("db_role", "user_id")

    def __init__(self, db_role, user_id):
        self.db_role = db_role
        self.user_id = user_id


class IdentityRefused(CommandError):
    """The connection does not prove the named operator. Nothing was written."""


def enforced(alias=None):
    """
    Whether identity is enforced for a command writing through `alias`.

    The DATABASE decides (`groups_operator_identity_enforced()`, an
    owner-written policy row): the operator controls their own environment,
    so the environment flag can only turn enforcement ON, never off. If the
    database cannot answer, enforcement is assumed (fail closed).
    """
    # The literal name (not ENV_FLAG) so the configuration register's scanner
    # sees what this reads (common/test_feature_flags.py).
    if os.getenv("SPARKLM_OPERATOR_IDENTITY", "").strip().lower() == ENFORCE:
        return True
    # The policy is one row for the whole database: with no alias, ask the
    # default connection, so `verify(user, None)` refuses instead of passing
    # silently while the owner enforces (QP-G90 review D-09).
    try:
        with connections[alias or "default"].cursor() as cursor:
            cursor.execute("select groups_operator_identity_enforced()")
            return bool(cursor.fetchone()[0])
    except Exception:
        return True


def shared_roles():
    """Every role known to be shared by more than one person (or by none)."""
    from groups.management.commands import _preimage_ops as ops

    service = set()
    for name in dir(ops):
        value = getattr(ops, name)
        if name.isupper() and name.endswith(("ROLES", "_ROLE")) and isinstance(
                value, (set, frozenset, dict)):
            service.update(value)
    service.update(ops.REFUSED_ROLES)
    # The `default` alias is the web application's own login: shared by
    # every request. Other aliases are personal only when configured so —
    # their USER is judged by the mapping, not assumed here.
    default_user = settings.DATABASES.get("default", {}).get("USER")
    return frozenset(ALWAYS_SHARED | service | ({default_user} - {None}))


def connected_login(alias):
    """
    What the server says about this connection's login. Never a password.

    Returns dict(session_user, current_user, authenticated, superuser).
    """
    with connections[alias].cursor() as cursor:
        cursor.execute(
            "select session_user, current_user, "
            "       (select usename from pg_stat_activity "
            "         where pid = pg_backend_pid()), "
            "       (select rolsuper from pg_roles where rolname = session_user)")
        session, current, authenticated, superuser = cursor.fetchone()
    return {"session_user": session, "current_user": current,
            "authenticated": authenticated, "superuser": bool(superuser)}


def _refuse(why):
    raise IdentityRefused(
        f"operator identity refused: {why}. Nothing has been written. "
        f"Each operator connects with their own database login, mapped to "
        f"their staff account (docs/OPERATOR_IDENTITY.md).")


def verify(operator, alias):
    """
    Prove that `operator` (a resolved staff User) is the person behind the
    connection `alias`. Returns the active mapping, or None when enforcement
    is off. Raises IdentityRefused otherwise.
    """
    if not enforced(alias):
        return None
    if not alias:
        _refuse("the command did not say which connection it writes through, "
                "so there is no login to check")
    try:
        login = connected_login(alias)
    except Exception as exc:  # no connection, no identity
        _refuse(f"the login of connection {alias!r} could not be read "
                f"({type(exc).__name__})")

    session = login["session_user"]
    if not session:
        _refuse("the connection reported no login")
    if login["authenticated"] != session:
        _refuse(f"the session identity ({session}) is not the login that "
                f"authenticated ({login['authenticated']}): SET SESSION "
                f"AUTHORIZATION impersonation")
    if login["superuser"]:
        _refuse(f"login {session} is a superuser, which can assume any "
                f"identity")
    if session in shared_roles():
        _refuse(f"login {session} is a shared role, not a person")

    # Through the SECURITY DEFINER lookup: operator roles hold no privilege
    # on the mapping or on the user table (production grants read only the
    # user id), and need none.
    with connections[alias].cursor() as cursor:
        cursor.execute("select groups_operator_identity_session_user_id()")
        mapped_user_id = cursor.fetchone()[0]
    if mapped_user_id is None:
        _refuse(f"login {session} is not mapped to any staff account")
    if mapped_user_id != operator.pk:
        _refuse(f"login {session} belongs to staff account "
                f"{_username(mapped_user_id)}, not {operator.username}")
    return Proof(db_role=session, user_id=mapped_user_id)


def _username(user_id):
    """For the refusal message only; read on `default`, never required."""
    from django.contrib.auth import get_user_model

    try:
        name = (get_user_model().objects.filter(pk=user_id)
                .values_list("username", flat=True).first())
    except Exception:
        name = None
    return name or f"#{user_id}"


def describe(mapping):
    """One header line: whether the operator was proven, and how."""
    if mapping is None:
        return ("NOT VERIFIED (enforcement off: the --operator name is "
                "taken on trust)")
    return f"verified: login {mapping.db_role}"
