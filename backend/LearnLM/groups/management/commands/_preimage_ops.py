"""
Shared guards for the pre-image operator commands (M2 P2.7, blocker J8).

Three commands — `preimage_capture`, `preimage_inspect`, `preimage_rollback` —
and one set of gates, here, so a check cannot be present in one command and
forgotten in another.

── The gates ───────────────────────────────────────────────────────────────

    1. operator     staff + active, via the established resolve_operator
    2. identity     the target really is the documented production database
    3. role         NOT census_ro (cannot write) and NOT pilot_rw (wrong scope)
    4. confirmation --confirm, per command, for every production write

Every one ABORTS. None degrades, none warns-and-continues, and there is
deliberately **no `--force`**: a general-purpose override is a gate that is
present in the code and absent in practice, because the one time it matters is
the one time somebody is in a hurry.

── Why the role check refuses two roles for opposite reasons ───────────────

`learnlm_census_ro` holds no write privilege, so a capture through it fails at
the server — late, after the operator believes it started. `learnlm_pilot_rw`
CAN write, and that is the danger: it is scoped to the reference pilot, and
using it here would put pre-image rows outside the privilege boundary that was
reviewed for them. One role is refused because it cannot, the other because it
should not.
"""

import re

from django.core.management.base import CommandError
from django.db import connections

from groups.management.commands import _question_trust as trust

#: The documented production database. A target that is not exactly this is
#: refused rather than assumed — a pre-image captured from the wrong database
#: is worse than none, because it looks like a safety net.
PRODUCTION_DATABASE = "neondb"

#: The ONLY roles permitted to write pre-image rows. An ALLOW-list, not a
#: deny-list (M2 P2.7, hardened once `learnlm_preimage_rw` existed).
#:
#: A deny-list naming the two roles to avoid let every OTHER role through —
#: including `neondb_owner`, which holds full write on every table in the
#: database. That makes the purpose-built least-privilege role decorative: the
#: capture would be *able* to run with the privilege to rewrite grading truth,
#: and the only thing stopping it would be the operator's memory.
#:
#: `learnlm_preimage_rw` is audited to hold SELECT+INSERT on the three
#: pre-image tables and NOTHING on groups_question, groups_questionapproval,
#: groups_referencesolution, groups_oracleexecution, groups_codesubmission or
#: any learner-state table. Requiring it means a capture physically cannot
#: touch grading truth, whatever the code does.
ALLOWED_WRITE_ROLES = frozenset({"learnlm_preimage_rw"})

#: The ONLY roles permitted to write grading truth during remediation.
#:
#: A SEPARATE list from the capture roles, and deliberately so. Capture and
#: remediation are different privileges: the capture role can read a question
#: and append a pre-image, and must never be able to change the thing it is
#: preserving. Sharing one list would mean granting the capture role the write
#: it exists to make unnecessary.
#:
#: The remediation role is expected to hold COLUMN-level UPDATE on exactly the
#: columns its action class touches — `content` for STATEMENT_REPAIR — so the
#: database refuses a write outside the approved scope even if this code asked
#: for one.
ALLOWED_REMEDIATION_ROLES = frozenset({"learnlm_remediate_rw"})

#: The ONLY roles permitted to rewrite a hidden-test suite.
#:
#: A THIRD list. Statement repair and hidden-test repair are different
#: privileges over the same table, and the remediation design fixed an order
#: between them: statement first, keys second. Sharing one role would make that
#: order a matter of discipline; two column-scoped roles make it a matter of
#: privilege, which is the only version that survives a hurried operator.
ALLOWED_HIDDEN_TEST_ROLES = frozenset({"learnlm_hidden_test_rw"})

#: The ONLY roles permitted to change a question's execution contract.
#:
#: A FOURTH list, for the same reason there is a third. A contract migration
#: does not edit a statement or a key — it changes what the stored inputs MEAN
#: when they are executed, which is a distinct authority over the same table.
#: Keeping it separate means the role that repaired a statement cannot re-point
#: a question at a different harness, and this one cannot touch the text or the
#: answers whose interpretation it is changing.
ALLOWED_CONTRACT_ROLES = frozenset({"learnlm_contract_rw"})

#: The ONLY roles permitted to change a question's starter code.
#:
#: A FIFTH list. `boilerplate_code` is the code every learner is HANDED, and it
#: is also where the declared signature lives — so this role's writes decide
#: both what a learner starts from and how the adapter will bind their
#: arguments. That is a distinct authority from repairing a statement, a key or
#: a contract version, and it gets its own role rather than being folded into
#: one that already exists.
ALLOWED_BOILERPLATE_ROLES = frozenset({"learnlm_boilerplate_rw"})

#: The roles permitted to perform a ROLLBACK.
#:
#: A restore writes back whatever a repair changed, so the roles that may undo
#: are exactly the roles that may do: the four column-scoped repair roles. Which
#: ONE of them is sufficient depends on the question — see
#: `rollback_privileges`, which derives the requirement from the fields that
#: actually differ. Capture (`learnlm_preimage_rw`) is deliberately absent: it
#: holds nothing on `groups_question` and could never restore one.
#:
#: The command previously named no list at all and inherited the CAPTURE
#: default, so it demanded the one role that cannot do the job — the same class
#: of bug as the statement gate that demanded INSERT.
ALLOWED_ROLLBACK_ROLES = (ALLOWED_REMEDIATION_ROLES | ALLOWED_HIDDEN_TEST_ROLES
                          | ALLOWED_CONTRACT_ROLES | ALLOWED_BOILERPLATE_ROLES)

#: The ONLY roles permitted to author a reference or record an execution.
#:
#: The first list whose privileges are not on `groups_question`. An oracle run
#: reads a question and writes provenance about it; it must never be able to
#: change the thing it is checking. Kept apart from the repair roles for the
#: same reason they are kept apart from each other — and, unlike them, this one
#: is refused UPDATE on `groups_question` entirely.
ALLOWED_ORACLE_ROLES = frozenset({"learnlm_oracle_rw"})

#: The ONLY roles permitted to record a human's approval of a question.
#:
#: An approval writes `groups_questionapproval` and NOTHING else — not the
#: question, not the keys, not the reference. It is the record that a person
#: read an artifact and vouched for it.
ALLOWED_APPROVAL_ROLES = frozenset({"learnlm_approve_rw"})

#: The ONLY roles permitted to promote a question to ORACLE_VERIFIED.
#:
#: Separate from approval, because the two acts are separate: approving says "I
#: read this artifact", promoting says "this artifact is what is live now, and
#: its answers may count". Promotion is the single most consequential write in
#: the system — after it, a wrong key stops being a bad practice question and
#: starts corrupting a learner model — so it gets its own role and its own
#: pair of columns.
ALLOWED_PROMOTION_ROLES = frozenset({"learnlm_promote_rw"})

#: The ONLY roles permitted to move a question along the status lifecycle.
#:
#: The last column of `groups_question` to get a writer, and the one every
#: other role in this milestone is explicitly denied — `learnlm_promote_rw`
#: most pointedly, because promotion must not be able to publish what it
#: trusts. Status and trust are two independent axes and they get two roles, so
#: no single connection can both verify a question and turn it on.
ALLOWED_STATUS_ROLES = frozenset({"learnlm_status_rw"})

#: Roles refused with a specific explanation rather than the generic message,
#: because these two are the ones an operator is most likely to reach for.
REFUSED_ROLES = {
    "learnlm_census_ro": (
        "the read-only census role holds no write privilege; a capture "
        "through it fails at the server after the operator believes it began"),
    "learnlm_pilot_rw": (
        "the pilot role is scoped to the P2.7 reference pilot; pre-image rows "
        "written through it would sit outside the privilege boundary that was "
        "reviewed for them"),
    "neondb_owner": (
        "the owner can write every table in the database, including "
        "groups_question; performing a capture with it would make the "
        "least-privilege capture role decorative"),
}


class GateFailure(CommandError):
    """A gate refused. Nothing has been written."""


def resolve_operator(username, alias=None):
    """
    The acting staff operator.

    Delegates to `_question_trust.resolve_operator` — the repository's existing
    convention (`is_staff` + `is_active`, not `User.role`, which is
    self-assignable on an AllowAny registration endpoint). A second
    authorization scheme would mean two definitions of "operator" that drift.
    """
    return trust.resolve_operator(username, alias)


def database_identity(alias):
    """(database, role, version) for the connected alias. Never a password."""
    with connections[alias].cursor() as cursor:
        cursor.execute("select current_database(), current_user, version()")
        database, role, version = cursor.fetchone()
    return database, role, version.split(" on ")[0]


def describe_target(alias):
    """
    Where this connection actually is, WITHOUT refusing either way.

    `gate_production_target` answers "is this the database I demanded?" and
    raises when it is not. Some commands instead need "which database is this?"
    so they can apply the production contract when it applies and stay usable
    on a throwaway database when it does not — the reference and oracle
    commands, which predate the operator aliases and are still run against
    local databases by their own test suites.
    """
    database, role, version = database_identity(alias)
    return {"database": database, "role": role, "server_version": version,
            "is_production": database == PRODUCTION_DATABASE}


def gate_production_target(alias, *, require_production):
    """
    Confirm the connection is (or is not) the documented production database.

    `require_production=False` is for local and test use and does NOT relax any
    other gate — it only inverts what this one is looking for, and the report
    is stamped accordingly.
    """
    database, role, version = database_identity(alias)

    if require_production and database != PRODUCTION_DATABASE:
        raise GateFailure(
            f"target database is {database!r}, not the documented production "
            f"database {PRODUCTION_DATABASE!r}. Refusing: a pre-image captured "
            f"from the wrong database looks like a safety net and is not one.")

    if not require_production and database == PRODUCTION_DATABASE:
        raise GateFailure(
            f"--local was given but the connection is the production database "
            f"{database!r}. Refusing rather than quietly treating production "
            f"as a scratch target.")

    return {"database": database, "role": role, "server_version": version,
            "is_production": database == PRODUCTION_DATABASE}


def gate_writing_role(alias, allowed=None):
    """
    Only an explicitly allowed role may write.

    `allowed` selects WHICH list applies — capture roles or remediation roles.
    They are separate because the privileges are separate.

    Checked BEFORE any write is attempted, so the refusal is a message rather
    than a permission error halfway through a batch — and an allow-list rather
    than a deny-list, so a role nobody considered is refused by default instead
    of permitted by default.
    """
    permitted = ALLOWED_WRITE_ROLES if allowed is None else allowed
    _database, role, _version = database_identity(alias)
    if role in permitted:
        return role

    reason = REFUSED_ROLES.get(role)
    if reason is not None:
        raise GateFailure(
            f"connected as {role!r}, which must not perform this operation: "
            f"{reason}. Reconnect as {' or '.join(sorted(permitted))}.")

    raise GateFailure(
        f"connected as {role!r}, which is not an authorized role for this "
        f"operation. Only {' or '.join(sorted(permitted))} may perform it. "
        f"Refusing a role nobody has reviewed rather than assuming it is safe.")


#: What each operation is about to do, as (table, column-or-None, privilege).
#: The gate proves THIS, rather than a generic "can write" that happens to be
#: true for a different reason.
CAPTURE_PROBE = (("groups_questionpreimage", None, "INSERT"),)
STATEMENT_REPAIR_PROBE = (("groups_question", "content", "UPDATE"),)
HIDDEN_TEST_REPAIR_PROBE = (
    ("groups_question", "hidden_test_cases", "UPDATE"),)
CONTRACT_REPAIR_PROBE = (
    ("groups_question", "execution_contract_version", "UPDATE"),)
BOILERPLATE_REPAIR_PROBE = (
    ("groups_question", "boilerplate_code", "UPDATE"),)

#: GR-106 (QP-G90): the operator-identity mapping decides who an operator IS.
#: No technical role may create, change, remove or truncate it: a role that
#: could map its own login to another staff account would defeat the check.
OPERATOR_IDENTITY_FORBIDDEN = tuple(
    (table, None, privilege)
    for table in ("groups_operatoridentity", "groups_operatoridentitypolicy")
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))

#: QP-G94 (GR-144): an activation is a recorded decision, superseded by a
#: new row and never edited. EVERY writing role's deny-list names these
#: three (the lists that include `CANONICAL_EVIDENCE_DENY` get them from
#: there), so no role that could rewrite which content is current passes
#: any production gate. Proved structurally by
#: test_qpg94_grants_canonical.test_every_deny_list_protects_activations.
VERSION_ACTIVATION_IMMUTABLE = tuple(
    ("groups_versionactivation", None, privilege)
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"))

#: QP-G94 review G-08: the Judge0 execution ledger is the durable record of
#: what was (possibly) paid for. Its triggers refuse UPDATE and DELETE, but
#: TRUNCATE is a privilege boundary only: a role able to truncate it would
#: erase the spend record that the unfinished-run refusal and the
#: across-restart budget read — a double-billing path. No role may UPDATE,
#: DELETE or TRUNCATE either table (the billed commands and the operator
#: command INSERT only). Proved structurally by
#: test_qpg94_review_fixes.test_every_deny_list_protects_the_ledger.
JUDGE0_LEDGER_IMMUTABLE = tuple(
    (table, None, privilege)
    for table in ("groups_judge0ledgerrun", "groups_judge0ledgerevent")
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"))

#: What EVERY writing deny-list carries: the operator-identity mapping
#: (GR-106) and the ledger's immutability (G-08).
_IDENTITY_AND_LEDGER = OPERATOR_IDENTITY_FORBIDDEN + JUDGE0_LEDGER_IMMUTABLE

#: QP-G91 (S8): the canonical evidence the authoring chain READS — versions
#: and their artifacts, certification headers and probes, activations — is
#: written only by its own writers (version_record_canonical,
#: certify_language, activate_version). No Oracle, approval or promotion
#: role may write it: a role that could insert a certification could vouch
#: for a binding nobody measured.
CANONICAL_EVIDENCE_TABLES = (
    "groups_questionversion", "groups_questionversionartifact",
    "groups_artifact", "groups_languagecertification",
    "groups_certificationevidence", "groups_versionactivation",
)
CANONICAL_EVIDENCE_DENY = tuple(
    (table, None, privilege)
    for table in CANONICAL_EVIDENCE_TABLES
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))

#: QP-G91 (S8) proposed one blanket `CANONICAL_READ_GRANTS` list here. QP-G94
#: (GR-152) replaced it with per-command lists proved against real roles:
#: see "THE CANONICAL CHAIN, PER COMMAND" below.


#: Privileges the operation must NOT hold. Checked at the same moment as the
#: required ones, so an over-granted role is refused rather than trusted.
#: Policy becomes a runtime check instead of a comment.
STATEMENT_REPAIR_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "status", "UPDATE"),
    ("groups_question", "trust_state", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY

#: The mirror image for hidden-test repair: `content` becomes forbidden and
#: `hidden_test_cases` becomes the one permitted write.
HIDDEN_TEST_REPAIR_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "status", "UPDATE"),
    ("groups_question", "trust_state", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY


#: And the third mirror: the contract role may change which harness runs, and
#: nothing about the text, the answers or the trust boundary it runs under.
CONTRACT_REPAIR_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "status", "UPDATE"),
    ("groups_question", "trust_state", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY

#: Boilerplate repair's mirror: the starter becomes the one permitted write and
#: everything it might be used to reach — the statement, the keys, the contract
#: it declares a signature for — becomes forbidden.
BOILERPLATE_REPAIR_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "status", "UPDATE"),
    ("groups_question", "trust_state", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY


#: A status transition writes ONE column of the question.
STATUS_TRANSITION_PROBE = (("groups_question", "status", "UPDATE"),)

#: The status role's mirror of the repair deny-lists, plus the one that matters
#: most: `trust_state`. Status says "this question is available"; trust says
#: "its answers have been proven". A role that could write both could publish
#: a question AND declare it verified, which is the entire separation this
#: milestone is built on, undone by one grant.
STATUS_TRANSITION_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "trust_state", "UPDATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    ("groups_questionapproval", None, "INSERT"),
    ("groups_questionapproval", None, "UPDATE"),
    ("groups_referencesolution", None, "INSERT"),
    ("groups_referencesolution", None, "UPDATE"),
    ("groups_oracleexecution", None, "INSERT"),
    ("groups_oracleexecution", None, "UPDATE"),
    # The audit trail is append-only in the model; this makes it append-only
    # in the database too. A role that can rewrite the record of what it did
    # is not audited, it is trusted — and a mutation sweep found that granting
    # UPDATE here changed nothing any test could see.
    ("groups_remediationaction", None, "UPDATE"),
    ("groups_remediationaction", None, "DELETE"),
    # The pre-image is what makes this write reversible. The role that relies
    # on one must not be able to create, alter or remove it.
    ("groups_questionpreimage", None, "INSERT"),
    ("groups_questionpreimage", None, "UPDATE"),
    ("groups_questionpreimage", None, "DELETE"),
    ("groups_remediationbatch", None, "INSERT"),
    ("groups_remediationbatch", None, "UPDATE"),
    # QP-G87: publication reads the evidence an approval rests on, and may
    # never manufacture, rewrite or remove it (DELETE and TRUNCATE since
    # QP-G88, review finding F-15: every deny-list now names the same three
    # destructive privileges on both evidence tables).
    ("groups_qualityrun", None, "INSERT"),
    ("groups_qualityrun", None, "UPDATE"),
    ("groups_qualityrun", None, "DELETE"),
    ("groups_qualityrun", None, "TRUNCATE"),
    ("groups_questionreview", None, "INSERT"),
    ("groups_questionreview", None, "UPDATE"),
    ("groups_questionreview", None, "DELETE"),
    ("groups_questionreview", None, "TRUNCATE"),
    # D-core's educational review (QP-G89, Agent D): no technical role
    # records an educational judgement.
    ("groups_educationalreview", None, "INSERT"),
    ("groups_educationalreview", None, "UPDATE"),
    ("groups_educationalreview", None, "DELETE"),
    ("groups_educationalreview", None, "TRUNCATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY

#: The COMPLETE production grant list for `learnlm_status_rw` (M2 P2.7h-8).
#:
#: Identical in shape to the four repair roles, because a status transition IS
#: a remediation-family write: it reads a frozen batch and a verified
#: pre-image, changes one column, and appends an append-only action. Those four
#: roles hold exactly SELECT on the question plus UPDATE on their one column,
#: SELECT on the batch and pre-image tables, and SELECT+INSERT on the action
#: table — the pre-image itself is written by `learnlm_preimage_rw` in a
#: separate, earlier command. This role is the fifth of that family.
STATUS_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT UPDATE (status) ON groups_question TO {role}",
    "GRANT SELECT ON groups_questionpreimage TO {role}",
    "GRANT SELECT ON groups_remediationbatch TO {role}",
    "GRANT SELECT, INSERT ON groups_remediationaction TO {role}",
    # Publication is gated on an approval, which means reading one.
    "GRANT SELECT ON groups_questionapproval TO {role}",
    "GRANT SELECT ON groups_referencesolution TO {role}",
    "GRANT SELECT ON groups_oracleexecution TO {role}",
    # QP-G87: and on the quality run and review that approval rests on,
    # re-validated exactly as promotion re-validates them. Read, never written.
    "GRANT SELECT ON groups_qualityrun TO {role}",
    "GRANT SELECT ON groups_questionreview TO {role}",
    # GR-115 (QP-G90): the exact QuestionVersion the evidence binds is
    # READ (never written) to resolve the live version.
    "GRANT SELECT ON groups_questionversion TO {role}",
    "GRANT SELECT ON groups_educationalreview TO {role}",
)


#: Authoring or reviewing a reference writes ONE table.
REFERENCE_WRITE_PROBE = (
    ("groups_referencesolution", None, "INSERT"),
    ("groups_referencesolution", None, "UPDATE"),
)

#: Recording what an execution produced writes ONE table.
ORACLE_EXECUTE_PROBE = (
    ("groups_oracleexecution", None, "INSERT"),
)

#: What an oracle connection must NOT be able to do — shared by both, because
#: the boundary is the same one: it may say what the reference produced, and it
#: may never change the question, approve it, or edit the record of either.
#:
#: `groups_question` UPDATE is named at TABLE level here on purpose: for this
#: role it must be false for every column. (QP-G95 correction: PostgreSQL's
#: has_table_privilege does NOT see a column-level grant; since QP-G95
#: `gate_write_privilege` also refuses any column-level INSERT/UPDATE for a
#: table-level deny entry, which is what makes "every column" true.)
ORACLE_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "UPDATE"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_questionapproval", None, "INSERT"),
    ("groups_questionapproval", None, "UPDATE"),
    ("groups_remediationaction", None, "INSERT"),
    ("groups_remediationaction", None, "UPDATE"),
    ("groups_questionpreimage", None, "INSERT"),
    ("groups_questionpreimage", None, "UPDATE"),
    ("groups_questionpreimage", None, "DELETE"),
    ("groups_referencesolution", None, "DELETE"),
    ("groups_oracleexecution", None, "UPDATE"),
    ("groups_oracleexecution", None, "DELETE"),
) + _IDENTITY_AND_LEDGER + CANONICAL_EVIDENCE_DENY

#: Recording a human's approval writes ONE table.
APPROVAL_PROBE = (("groups_questionapproval", None, "INSERT"),)

#: The COMPLETE production grant list for `learnlm_approve_rw` (M2 P2.7h-6).
#:
#: Here rather than in a hand-written .sql file so the privileges the role is
#: given and the privileges the code needs cannot drift apart: the DDL is
#: generated from this tuple, and a test runs the real command with SET ROLE
#: against a role built from this tuple and nothing else. Every line is a read
#: the approval path actually performs, traced through the code:
#:
#:   groups_question           `resolve_question`, through the alias
#:   groups_referencesolution  `canonical_reference`, via the question's
#:                             related manager, which inherits the alias
#:   groups_oracleexecution    `collect_case_evidence` and
#:                             `_execution_provenance` — the evidence the
#:                             digest is computed from, read on the SAME
#:                             connection as the question (P2.7h-6)
#:   groups_user (id ONLY)     Django validates FK existence in `full_clean`
#:                             through the object's own connection. It issues
#:                             `SELECT 1 ... WHERE id = %s`, so column-scoped
#:                             SELECT on the primary key is enough — the role
#:                             cannot read an email or a password hash.
#:   groups_questionapproval   INSERT for the row; SELECT because PostgreSQL
#:                             requires it for the `RETURNING id` Django uses
#:                             to populate the pk, and because the duplicate
#:                             check reads existing approvals.
#:
#: Not present, deliberately: any write on groups_question (an approver must
#: not be able to enact its own judgement), any write on the reference or the
#: executions (it must not be able to manufacture the evidence it vouches for),
#: and anything at all on the pre-image, remediation or submission tables.
#:
#: Also NOT present: a grant on `groups_questionapproval_id_seq`. It was in the
#: first draft of this list, on the assumption the pk is a `bigserial`. It is
#: `GENERATED BY DEFAULT AS IDENTITY`, whose sequence is owned by the table and
#: needs no separate privilege — the minimality test proved the grant does
#: nothing, so it came out rather than staying in "to be safe".
APPROVAL_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT SELECT ON groups_referencesolution TO {role}",
    "GRANT SELECT ON groups_oracleexecution TO {role}",
    "GRANT SELECT (id) ON groups_user TO {role}",
    "GRANT SELECT, INSERT ON groups_questionapproval TO {role}",
    # QP-G87: the quality evidence and the review an approval rests on are
    # READ here, never written — the approver must not be able to
    # manufacture either (GR-102, GR-104).
    "GRANT SELECT ON groups_qualityrun TO {role}",
    "GRANT SELECT ON groups_questionreview TO {role}",
    # GR-115 (QP-G90): the exact QuestionVersion the evidence binds is
    # READ (never written) to resolve the live version.
    "GRANT SELECT ON groups_questionversion TO {role}",
    "GRANT SELECT ON groups_educationalreview TO {role}",
)

#: Recording a quality-gate run writes ONE table (QP-G87, GR-102).
QUALITY_RUN_PROBE = (("groups_qualityrun", None, "INSERT"),)

#: The complete grant list for `quality_gate --record` (QP-G87, GR-102).
#:
#: Held by the ORACLE role in production: the gate is execution evidence, run
#: by the same operator alias that runs the reference, and keeping it off the
#: approval role is the point — an approver who could insert a quality run
#: could vouch for a verdict nobody measured. Proved sufficient and minimal by
#: `test_qpg87_authoring_integrity`, the same way as the lists above.
#:
#:   groups_question SELECT          the question the gate measures
#:   groups_referencesolution SELECT the canonical reference the run binds to
#:   groups_user SELECT (id)         `full_clean` validates `recorded_by`
#:   groups_qualityrun SELECT+INSERT the row; SELECT for `RETURNING id`
QUALITY_RUN_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT SELECT ON groups_referencesolution TO {role}",
    "GRANT SELECT (id) ON groups_user TO {role}",
    "GRANT SELECT, INSERT ON groups_qualityrun TO {role}",
    # GR-115 (QP-G90): the exact QuestionVersion the evidence binds is
    # READ (never written) to resolve the live version.
    "GRANT SELECT ON groups_questionversion TO {role}",
)

#: Recording a review writes ONE table (QP-G87, GR-104).
REVIEW_RECORD_PROBE = (("groups_questionreview", None, "INSERT"),)

#: The complete grant list for `question_review_record` (QP-G87, GR-104).
#:
#: Held by the APPROVAL role in production, beside `APPROVAL_ROLE_GRANTS`; no
#: new role is invented. Four-eyes is therefore NOT a database role boundary:
#: it is enforced on the recorded ACCOUNTS (reviewer != approver, in code and
#: by the `approval_review_is_independent` CHECK), and operator accounts are
#: named by `--operator`, which is not authenticated (GR-106).
REVIEW_RECORD_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT SELECT ON groups_referencesolution TO {role}",
    "GRANT SELECT ON groups_oracleexecution TO {role}",
    "GRANT SELECT ON groups_qualityrun TO {role}",
    "GRANT SELECT (id) ON groups_user TO {role}",
    "GRANT SELECT, INSERT ON groups_questionreview TO {role}",
    # GR-115 (QP-G90): the exact QuestionVersion the evidence binds is
    # READ (never written) to resolve the live version.
    "GRANT SELECT ON groups_questionversion TO {role}",
    # GR-153 (QP-G94): three distinct people. The technical reviewer may
    # not be the educational reviewer of this content, nor its approver,
    # so the review step READS both records (never writes them).
    "GRANT SELECT ON groups_educationalreview TO {role}",
    "GRANT SELECT ON groups_questionapproval TO {role}",
)

#: Promotion writes ONE column of the question and TWO of the approval.
#:
#: An earlier version demanded UPDATE on `groups_question.status` as well. The
#: command never writes `status` — it refuses a DRAFT rather than advancing one
#: — so the probe was demanding a privilege nothing uses, and a role built to
#: satisfy it could publish a question as a side effect of being allowed to
#: promote one. `status` is on the forbidden list now instead.
#:
#: The two approval columns are the promotion stamp. `question_promote` writes
#: `approval.promoted_at` and `approval.promoted_by`, which the previous
#: contract simultaneously required (by performing it) and forbade (by listing
#: table-level UPDATE on groups_questionapproval as excess privilege). That
#: contract could not be satisfied by any role: grant it and the forbidden
#: check refuses, withhold it and the write fails mid-transaction.
#: What a command must be able to READ and APPEND to record an action
#: (M2 P2.7h-36).
#:
#: Every role that files a `RemediationAction` already holds exactly this set:
#: SELECT on the batch, the pre-image and the action table, plus INSERT on the
#: action table — and never UPDATE or DELETE on it, so append-only is a
#: PRIVILEGE, not a convention.
#:
#: `learnlm_promote_rw` held none of it, because promotion records itself by
#: stamping the approval rather than filing an action. Demotion has nothing to
#: stamp, so it files an action — and the first production dry-run of
#: `question_demote` failed on `permission denied for table
#: groups_remediationbatch`. Same shape as the Phase 16 gap: the role could
#: write its own column and could not reach the trail that makes the write
#: accountable.
ACTION_RECORDING_READS = (
    "groups_remediationbatch",
    "groups_questionpreimage",
    "groups_remediationaction",
)

#: The one table an action-recording role must be able to APPEND to.
ACTION_RECORDING_APPEND = "groups_remediationaction"

ACTION_RECORDING_GRANTS = tuple(
    f"GRANT SELECT ON {table} TO {{role}}" for table in ACTION_RECORDING_READS
) + (f"GRANT INSERT ON {ACTION_RECORDING_APPEND} TO {{role}}",)

#: Privileges an action-recording role must NOT hold: the trail is append-only.
ACTION_RECORDING_FORBIDDEN = (
    (ACTION_RECORDING_APPEND, None, "UPDATE"),
    (ACTION_RECORDING_APPEND, None, "DELETE"),
    (ACTION_RECORDING_APPEND, None, "TRUNCATE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY

#: Demotion writes ONE column and stamps nothing (M2 P2.7h-35).
#:
#: Narrower than PROMOTION_PROBE on purpose: promotion also records
#: `promoted_at`/`promoted_by` on the approval, because a promotion is
#: something that HAPPENED to that approval. A demotion is not an event on the
#: approval — the approval remains exactly what it was, a record that a person
#: once approved a specific artifact. Withdrawing trust must not rewrite it.
DEMOTION_PROBE = (
    ("groups_question", "trust_state", "UPDATE"),
    # Demotion clears the language marker in the same statement (P2.36). A
    # role holding only `trust_state` would pass this gate and then fail
    # mid-write; probing both makes the refusal happen before the lock.
    ("groups_question", "verified_language", "UPDATE"),
)

#: The same role, and therefore the same must-not-touch set as promotion.
#: Reused rather than restated: two lists that agree today are two lists that
#: disagree after the next edit, and the one that drifts is the one guarding
#: a live question.
ALLOWED_DEMOTION_ROLES = ALLOWED_PROMOTION_ROLES

PROMOTION_PROBE = (
    ("groups_question", "trust_state", "UPDATE"),
    # Promotion writes the language marker alongside the trust state, and a
    # database CHECK makes ORACLE_VERIFIED without one impossible — so a role
    # missing this column cannot promote at all (P2.36).
    ("groups_question", "verified_language", "UPDATE"),
    ("groups_questionapproval", "promoted_at", "UPDATE"),
    ("groups_questionapproval", "promoted_by_id", "UPDATE"),
)

#: An approver records a judgement; it must not be able to enact it.
APPROVAL_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "UPDATE"),
    ("groups_question", None, "DELETE"),
    ("groups_questionapproval", None, "UPDATE"),
    ("groups_questionapproval", None, "DELETE"),
    ("groups_referencesolution", None, "INSERT"),
    ("groups_referencesolution", None, "UPDATE"),
    ("groups_oracleexecution", None, "INSERT"),
    ("groups_oracleexecution", None, "UPDATE"),
    # QP-G87: the approver reads quality evidence and may never write it, and
    # may append reviews (same production role) but never rewrite one.
    ("groups_qualityrun", None, "INSERT"),
    ("groups_qualityrun", None, "UPDATE"),
    ("groups_qualityrun", None, "DELETE"),
    ("groups_qualityrun", None, "TRUNCATE"),
    ("groups_questionreview", None, "UPDATE"),
    ("groups_questionreview", None, "DELETE"),
    ("groups_questionreview", None, "TRUNCATE"),
    # D-core's educational review (QP-G89, Agent D): no technical role
    # records an educational judgement.
    ("groups_educationalreview", None, "INSERT"),
    ("groups_educationalreview", None, "UPDATE"),
    ("groups_educationalreview", None, "DELETE"),
    ("groups_educationalreview", None, "TRUNCATE"),
) + _IDENTITY_AND_LEDGER + CANONICAL_EVIDENCE_DENY

#: What `quality_gate --record` must NOT be able to do: everything the oracle
#: role may not, plus rewriting a recorded run or authoring a review.
QUALITY_RUN_FORBIDDEN = ORACLE_FORBIDDEN + (
    ("groups_qualityrun", None, "UPDATE"),
    ("groups_qualityrun", None, "DELETE"),
    ("groups_qualityrun", None, "TRUNCATE"),
    ("groups_questionreview", None, "INSERT"),
    ("groups_questionreview", None, "UPDATE"),
    ("groups_questionreview", None, "DELETE"),
    ("groups_questionreview", None, "TRUNCATE"),
)

#: What `question_review_record` must NOT be able to do. The same production
#: role as approval, so approval's own deny-list applies unchanged.
REVIEW_RECORD_FORBIDDEN = APPROVAL_FORBIDDEN

#: A promoter enacts a judgement; it must not be able to author one, nor to
#: reach any of the grading truth the approved artifact pins down.
#: Column-scoped throughout, because a table-level UPDATE deny entry cannot
#: tell "may stamp the promotion" from "may rewrite the approval" (since
#: QP-G95 a table-level deny entry refuses ANY column grant of it, which
#: would refuse the legitimate stamp). Every column of
#: `groups_question` except `trust_state`, and every column of
#: `groups_questionapproval` except the two stamp columns, is named here, so
#: the deny-list is complete rather than representative.
PROMOTION_FORBIDDEN = (
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", "title", "UPDATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "base_difficulty", "UPDATE"),
    ("groups_question", "topic_id", "UPDATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    # Promotion does not publish. Advancing `status` is a separate decision
    # with its own consequences — a PUBLISHED + ORACLE_VERIFIED question is
    # the only kind whose submissions teach the adaptive model.
    ("groups_question", "status", "UPDATE"),
    ("groups_questionapproval", None, "INSERT"),
    ("groups_questionapproval", None, "DELETE"),
    ("groups_questionapproval", "question_id", "UPDATE"),
    ("groups_questionapproval", "reference_id", "UPDATE"),
    ("groups_questionapproval", "reference_source_hash", "UPDATE"),
    ("groups_questionapproval", "artifact_digest", "UPDATE"),
    ("groups_questionapproval", "artifact_schema_version", "UPDATE"),
    ("groups_questionapproval", "quality_outcome", "UPDATE"),
    ("groups_questionapproval", "approved_by_id", "UPDATE"),
    ("groups_questionapproval", "approved_at", "UPDATE"),
    ("groups_questionapproval", "reviewed_by_id", "UPDATE"),
    ("groups_questionapproval", "reviewed_at", "UPDATE"),
    ("groups_questionapproval", "executed_by_id", "UPDATE"),
    ("groups_questionapproval", "executed_at", "UPDATE"),
    ("groups_questionapproval", "created_at", "UPDATE"),
    # QP-G87: the evidence an approval rests on is part of the judgement.
    ("groups_questionapproval", "quality_run_id", "UPDATE"),
    ("groups_questionapproval", "review_id", "UPDATE"),
    ("groups_referencesolution", None, "INSERT"),
    ("groups_referencesolution", None, "UPDATE"),
    ("groups_oracleexecution", None, "INSERT"),
    ("groups_oracleexecution", None, "UPDATE"),
    ("groups_qualityrun", None, "INSERT"),
    ("groups_qualityrun", None, "UPDATE"),
    ("groups_qualityrun", None, "DELETE"),
    ("groups_qualityrun", None, "TRUNCATE"),
    ("groups_questionreview", None, "INSERT"),
    ("groups_questionreview", None, "UPDATE"),
    ("groups_questionreview", None, "DELETE"),
    ("groups_questionreview", None, "TRUNCATE"),
    # D-core's educational review (QP-G89, Agent D): no technical role
    # records an educational judgement.
    ("groups_educationalreview", None, "INSERT"),
    ("groups_educationalreview", None, "UPDATE"),
    ("groups_educationalreview", None, "DELETE"),
    ("groups_educationalreview", None, "TRUNCATE"),
) + _IDENTITY_AND_LEDGER + CANONICAL_EVIDENCE_DENY

#: The COMPLETE production grant list for `learnlm_promote_rw` (M2 P2.7h-7).
#:
#: Same discipline as `APPROVAL_ROLE_GRANTS`: the DDL is generated from this
#: tuple, and the tests build a role from it over a real second connection and
#: prove it both sufficient and minimal. Every line traced to the code:
#:
#:   groups_question SELECT      `resolve_question`, through the alias
#:   groups_question UPDATE      one column — `trust_state`. The row is also
#:     (trust_state)             locked FOR UPDATE, which PostgreSQL permits on
#:                               the strength of an UPDATE privilege on any
#:                               column of the table.
#:   groups_referencesolution    `canonical_reference`, re-derived live rather
#:     SELECT                    than trusted from the approval
#:   groups_oracleexecution      `collect_case_evidence`, rebuilt so the digest
#:     SELECT                    is recomputed from provenance, not read back
#:   groups_questionapproval     `current_for`, and the promotion stamp. UPDATE
#:     SELECT + UPDATE           is column-scoped to the two stamp columns, so
#:     (promoted_at,             the promoter cannot alter the judgement it is
#:      promoted_by_id)          acting on — not the digest, not the quality
#:                               verdict, not who approved it.
#:
#: Not present, unlike the approval role: SELECT on `groups_user(id)`. The
#: approval path calls `full_clean` on a new row, which makes Django verify
#: every FK through the object's own connection; promotion writes named columns
#: on rows that already exist, so no FK is ever validated. The minimality test
#: proved the grant unnecessary and it came out.
#:
#: Not present: INSERT on groups_questionapproval. A promoter that could author
#: an approval could promote anything it liked; the whole point of splitting
#: the two roles is that the database refuses it.
PROMOTION_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    # `verified_language` joined `trust_state` in P2.36 — promotion writes
    # both in ONE statement, and a database CHECK makes ORACLE_VERIFIED
    # without a language impossible, so a grant covering only `trust_state`
    # cannot promote anything at all. Column-scoped as before: the promoter
    # still cannot touch content, hidden tests or status.
    "GRANT UPDATE (trust_state, verified_language) ON groups_question "
    "TO {role}",
    "GRANT SELECT ON groups_referencesolution TO {role}",
    "GRANT SELECT ON groups_oracleexecution TO {role}",
    "GRANT SELECT ON groups_questionapproval TO {role}",
    "GRANT UPDATE (promoted_at, promoted_by_id) ON groups_questionapproval "
    "TO {role}",
    # QP-G87: promotion re-validates the bound quality run and the recorded
    # review against live state, so it reads both — and writes neither.
    "GRANT SELECT ON groups_qualityrun TO {role}",
    "GRANT SELECT ON groups_questionreview TO {role}",
    # GR-115 (QP-G90): the exact QuestionVersion the evidence binds is
    # READ (never written) to resolve the live version.
    "GRANT SELECT ON groups_questionversion TO {role}",
    "GRANT SELECT ON groups_educationalreview TO {role}",
)

# ═══════════════════════════════════════════════════════════════════════
# THE CANONICAL CHAIN, PER COMMAND (QP-G94, GR-152)
#
# Each list below is the COMPLETE grant set one canonical (`--version`)
# command needs, proved by `groups/test_qpg94_grants_canonical.py` against a
# real NON-SUPERUSER login (NOINHERIT, `-c role=<service role>`, exactly as
# production connects): with the list the real command succeeds through the
# PRODUCTION gates, and with any one line removed it refuses before writing.
# A production role is the UNION of the lists of the commands it runs
# (`production_role_grants`); the same test proves each union still
# passes every one of its commands' forbidden checks.
#
# `CANONICAL_READ_GRANTS` (QP-G91) was one blanket list of fourteen SELECTs
# for every role. It is superseded by these per-command lists and kept only
# as their union of SELECTs, for the documents that cite it.
# ═══════════════════════════════════════════════════════════════════════

#: The ONLY roles permitted to record a canonical QuestionVersion (and the
#: legacy snapshot it descends from). Writes the version tables and nothing
#: else: never the question, never any evidence about it.
ALLOWED_VERSION_ROLES = frozenset({"learnlm_version_rw"})

#: The ONLY roles permitted to record a language certification: the header,
#: its per-probe evidence, and the runtime identity/observation it binds.
ALLOWED_CERTIFY_ROLES = frozenset({"learnlm_certify_rw"})

#: The ONLY roles permitted to record an educational review. A separate role
#: from the technical reviewer and the approver: three people, three logins,
#: and no technical role can record an educational judgement.
ALLOWED_EDUCATIONAL_ROLES = frozenset({"learnlm_educate_rw"})

#: What each new writer is about to do, for its production gate.
VERSION_RECORD_PROBE = (
    ("groups_questionversion", None, "INSERT"),
    ("groups_artifact", None, "INSERT"),
    ("groups_questionversionartifact", None, "INSERT"),
)
CERTIFY_PROBE = (
    ("groups_languagecertification", None, "INSERT"),
    ("groups_certificationevidence", None, "INSERT"),
    ("groups_runtimeidentity", None, "INSERT"),
    ("groups_runtimeobservation", None, "INSERT"),
)
EDUCATIONAL_REVIEW_PROBE = (("groups_educationalreview", None, "INSERT"),)

#: Every column of `groups_question`: no canonical writer below may UPDATE
#: any of them. (QP-G95: has_table_privilege alone does NOT see a column
#: grant; `gate_write_privilege` adds has_any_column_privilege for every
#: table-level INSERT/UPDATE deny entry, so this covers every column.)
_QUESTION_WRITES = tuple(
    ("groups_question", None, privilege)
    for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))


def _deny(*tables):
    """INSERT, UPDATE, DELETE, TRUNCATE on each table."""
    return tuple((table, None, privilege) for table in tables
                 for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"))


#: The judgement and execution evidence no version/certification/education
#: writer may touch.
_JUDGEMENT_TABLES = (
    "groups_questionapproval", "groups_questionreview", "groups_qualityrun",
    "groups_oracleexecution", "groups_referencesolution",
    "groups_remediationaction", "groups_remediationbatch",
    "groups_questionpreimage",
)

VERSION_RECORD_FORBIDDEN = (
    _QUESTION_WRITES + _deny(*_JUDGEMENT_TABLES)
    + _deny("groups_educationalreview", "groups_languagecertification",
            "groups_certificationevidence", "groups_versionactivation",
            "groups_runtimeidentity", "groups_runtimeobservation")
    + (("groups_questionversion", None, "UPDATE"),
       ("groups_questionversion", None, "DELETE"),
       ("groups_questionversion", None, "TRUNCATE"),
       ("groups_artifact", None, "UPDATE"),
       ("groups_artifact", None, "DELETE"),
       ("groups_artifact", None, "TRUNCATE"),
       ("groups_questionversionartifact", None, "UPDATE"),
       ("groups_questionversionartifact", None, "DELETE"),
       ("groups_questionversionartifact", None, "TRUNCATE"))
    + _IDENTITY_AND_LEDGER)

CERTIFY_FORBIDDEN = (
    _QUESTION_WRITES + _deny(*_JUDGEMENT_TABLES)
    + _deny("groups_educationalreview", "groups_versionactivation",
            "groups_questionversion", "groups_questionversionartifact",
            "groups_artifact")
    + tuple((table, None, privilege)
            for table in ("groups_languagecertification",
                          "groups_certificationevidence",
                          "groups_runtimeidentity",
                          "groups_runtimeobservation")
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"))
    + _IDENTITY_AND_LEDGER)

EDUCATIONAL_REVIEW_FORBIDDEN = (
    _QUESTION_WRITES + _deny(*_JUDGEMENT_TABLES) + CANONICAL_EVIDENCE_DENY
    + _deny("groups_runtimeidentity", "groups_runtimeobservation")
    + (("groups_educationalreview", None, "UPDATE"),
       ("groups_educationalreview", None, "DELETE"),
       ("groups_educationalreview", None, "TRUNCATE"))
    + _IDENTITY_AND_LEDGER)

def _reads(*tables):
    """One `GRANT SELECT` line per table: minimality is proved per line."""
    return tuple(f"GRANT SELECT ON {table} TO {{role}}" for table in tables)


def _appends(*tables):
    return tuple(f"GRANT INSERT ON {table} TO {{role}}" for table in tables)


_PREREQUISITES = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
)

#: `full_clean` validates a new row's actor FK on the write connection: the
#: primary key and nothing else (never a password hash or an email).
_USER_ID = ("GRANT SELECT (id) ON groups_user TO {role}",)

#: What every canonical branch reads to resolve and re-derive one version:
#: the version, its manifest links and artifact contents, the question.
_VERSION_READS = _reads("groups_question", "groups_questionversion",
                        "groups_questionversionartifact", "groups_artifact")

#: Certification works from the version alone: it never reads the question.
_VERSION_READS_NO_QUESTION = _VERSION_READS[1:]

#: ... and to re-derive certification on the runtime it ran on.
_CERTIFICATION_READS = _reads(
    "groups_referencesolution", "groups_runtimeidentity",
    "groups_runtimeobservation", "groups_languagecertification",
    "groups_certificationevidence")

#: Recording a review or an approval never re-reads the runtime observation.
_CERTIFICATION_READS_NO_OBSERVATION = tuple(
    g for g in _CERTIFICATION_READS if "runtimeobservation" not in g)

#: ... and the whole technical + educational evidence chain.
_CHAIN_READS = _reads(
    "groups_versionactivation", "groups_oracleexecution",
    "groups_qualityrun", "groups_questionreview", "groups_educationalreview")

#: Agent B's durable Judge0 ledger (GR-148): every billed campaign appends a
#: run header and its events BEFORE and AFTER each provider call. Append
#: only: read (resume / unfinished-run refusal) and insert, never rewrite.
#:
#: GR-159 (QP-G95): these are the ONLY lists that may read the provider
#: submission token (`groups_judge0ledgerevent.token`) — the billed commands
#: that open and RESUME runs and must re-poll a paid-for submission by it.
#: Every other ledger reader uses `LEDGER_OPERATOR_GRANTS` below, which
#: names every event column EXCEPT the token.
_LEDGER = (_reads("groups_judge0ledgerrun", "groups_judge0ledgerevent")
           + _appends("groups_judge0ledgerrun", "groups_judge0ledgerevent"))
_LEDGER_WRITES = frozenset({("groups_judge0ledgerrun", "INSERT"),
                            ("groups_judge0ledgerevent", "INSERT")})

#: The two ledger tables, and the one secret column in them.
LEDGER_TABLES = ("groups_judge0ledgerrun", "groups_judge0ledgerevent")
LEDGER_TOKEN_COLUMN = ("groups_judge0ledgerevent", "token")

#: GR-159: every column of `groups_judge0ledgerevent` but `token`. Written
#: out rather than derived from the model, so a column added later is NOT
#: readable by the token-free roles until someone decides it is not a secret
#: (test_qpg95_ledger_access proves this list is exactly "all columns minus
#: the token" for the current model).
LEDGER_EVENT_PUBLIC_COLUMNS = (
    "id", "run_id", "kind", "source_sha256", "stdin_sha256", "occurrence",
    "attempt", "result_class", "outcome", "status_id", "category", "verdict",
    "detail", "polls", "recorded_by_id", "created_at",
)

#: GR-159: the production roles whose lists read the token (they drive and
#: resume billed runs). No other production role holds ANY ledger privilege.
LEDGER_TOKEN_ROLES = frozenset({"learnlm_oracle_rw", "learnlm_certify_rw"})

#: GR-159: production carries `ALTER DEFAULT PRIVILEGES` (neondb_owner ->
#: tables -> learnlm_census_ro = SELECT; docs/P2_7_RESEED_MIGRATION_BLOCKED.md
#: §6), so creating the ledger tables (migration 0068) silently gives the
#: census role SELECT on them — token included. Run these as the owner
#: right after 0068 is applied (docs/PRODUCTION_ROLES_AND_GRANTS.md §4).
LEDGER_CENSUS_REVOKES = tuple(f"REVOKE ALL ON {table} FROM {{role}}"
                              for table in LEDGER_TABLES)

#: `version_record_canonical` (learnlm_version_rw).
VERSION_ROLE_GRANTS = (
    _PREREQUISITES + _VERSION_READS
    + _appends("groups_questionversion", "groups_artifact",
               "groups_questionversionartifact"))

#: `question_versions --apply` (learnlm_version_rw, GR-155). A legacy
#: snapshot reads the question, the latest version and (to classify the
#: change) its artifacts, and appends the same three version tables: the
#: same list, proved separately for this command by
#: test_qpg95_writer_gates.
QUESTION_VERSIONS_GRANTS = VERSION_ROLE_GRANTS

#: `certify_language --runner judge0 --record` (learnlm_certify_rw).
CERTIFY_ROLE_GRANTS = (
    _PREREQUISITES + _VERSION_READS_NO_QUESTION + _CERTIFICATION_READS
    + _USER_ID
    + _LEDGER
    + _appends("groups_runtimeidentity", "groups_runtimeobservation",
               "groups_languagecertification",
               "groups_certificationevidence"))

#: `educational_review_record` (learnlm_educate_rw). Reads the technical
#: review and the approval because the three-person rule (GR-153) compares
#: the educator with both recorded actors.
#: QP-G95 (GR-155): and the question itself — a REVISE/REJECT reports what
#: is already in force (status / trust, review D-06) AFTER its row commits;
#: without this read that report failed with "permission denied" once the
#: review was recorded (proved by test_qpg95_writer_gates
#: ::test_an_educational_objection_records_in_production). Read only.
EDUCATIONAL_ROLE_GRANTS = (
    _PREREQUISITES
    + _reads("groups_question", "groups_questionversion",
             "groups_questionreview", "groups_questionapproval",
             "groups_educationalreview")
    + _USER_ID + _appends("groups_educationalreview"))

#: `oracle_execute --version --runner judge0 --execute` (learnlm_oracle_rw).
CANONICAL_ORACLE_EXECUTE_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS
    + _reads("groups_versionactivation", "groups_oracleexecution")
    + _USER_ID + _LEDGER + _appends("groups_oracleexecution"))

#: `quality_gate --version --runner judge0 --record` (learnlm_oracle_rw).
CANONICAL_QUALITY_RUN_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS
    + _reads("groups_versionactivation", "groups_qualityrun")
    + _USER_ID + _LEDGER + _appends("groups_qualityrun"))

#: `question_review --version` (read-only digest preview, approve role).
CANONICAL_REVIEW_PREVIEW_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS + _CHAIN_READS)

#: `question_review_record --version` (learnlm_approve_rw).
CANONICAL_REVIEW_RECORD_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS_NO_OBSERVATION
    + _CHAIN_READS
    # GR-153: the three-person rule compares the reviewer with the approval.
    + _reads("groups_questionapproval") + _USER_ID
    + _appends("groups_questionreview"))

#: `question_approve --version` (learnlm_approve_rw).
CANONICAL_APPROVAL_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS_NO_OBSERVATION
    + _CHAIN_READS
    + _reads("groups_questionapproval") + _USER_ID
    + _appends("groups_questionapproval"))

#: `question_promote --version` (learnlm_promote_rw). Column-scoped UPDATE
#: exactly as the legacy list; it is also what lets it lock both rows.
CANONICAL_PROMOTION_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS + _CHAIN_READS
    + _reads("groups_questionapproval")
    + ("GRANT UPDATE (trust_state, verified_language) ON groups_question "
       "TO {role}",
       "GRANT UPDATE (promoted_at, promoted_by_id) ON "
       "groups_questionapproval TO {role}"))

#: `question_status --to PUBLISHED` on a canonical question
#: (learnlm_status_rw).
CANONICAL_STATUS_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS + _CHAIN_READS
    + _reads("groups_questionapproval", "groups_remediationbatch",
             "groups_questionpreimage", "groups_remediationaction")
    + ("GRANT UPDATE (status) ON groups_question TO {role}",)
    + _appends("groups_remediationaction"))

#: `question_trust_report --version` (read-only; the census role).
CANONICAL_TRUST_REPORT_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _CERTIFICATION_READS + _CHAIN_READS
    + _reads("groups_questionapproval"))

_GRANT_LINE = re.compile(
    r"^GRANT (?P<privileges>[A-Z, ]+?)(?: \((?P<columns>[^)]*)\))? ON "
    r"(?P<table>groups_\w+) TO \{role\}$")


def privilege_probe(grants):
    """
    The (table, column-or-None, privilege) triples a grant list confers on
    tables — the form `gate_write_privilege(required=...)` checks. Derived
    from the list itself, so a production gate built on it refuses BEFORE
    any read, provider call or write when ANY line is missing, rather than
    at the first statement that needs it (QP-G94 finding D-F2: a missing
    SELECT was found only after the Judge0 submissions were billed).
    CONNECT, schema USAGE and function EXECUTE lines are not table
    privileges and are skipped.
    """
    probe = []
    for grant in grants:
        match = _GRANT_LINE.match(grant)
        if match is None:
            continue
        columns = ([c.strip() for c in match["columns"].split(",")]
                   if match["columns"] else [None])
        for privilege in (p.strip() for p in match["privileges"].split(",")):
            probe.extend((match["table"], column, privilege)
                         for column in columns)
    return tuple(probe)


#: The proposed activation writer (GR-144, Agent A's `activate_version`).
ALLOWED_ACTIVATION_ROLES = frozenset({"learnlm_activate_rw"})

#: An activation writes ONE table.
ACTIVATION_PROBE = (("groups_versionactivation", None, "INSERT"),)

#: An activation role may not rewrite or remove an activation, write any
#: other canonical evidence, change the question (content, status or trust
#: — table-level UPDATE covers every column), author an approval, review or
#: quality run, or write the operator-identity mapping.
ACTIVATION_FORBIDDEN = tuple(
    entry for entry in CANONICAL_EVIDENCE_DENY
    if entry != ("groups_versionactivation", None, "INSERT")) + _deny(
    "groups_question", "groups_questionapproval", "groups_questionreview",
    "groups_qualityrun", "groups_educationalreview",
    "groups_referencesolution", "groups_oracleexecution",
) + _IDENTITY_AND_LEDGER

#: Row locks (QP-G94 decision, proved by test_qpg94_grants_locking): any
#: row lock needs UPDATE on at least one column, and ONE column grant
#: enables every lock mode AND that column's write. The activation role
#: therefore holds NO UPDATE on groups_question; it takes the question-row
#: FOR UPDATE through the owner-defined SECURITY DEFINER function migration
#: 0067 creates (PUBLIC revoked), granted EXECUTE here.
ACTIVATION_LOCK_FUNCTION = "groups_lock_question_for_activation"
ACTIVATION_LOCK_GRANT = (f"GRANT EXECUTE ON FUNCTION "
                         f"{ACTIVATION_LOCK_FUNCTION}(bigint) TO {{role}}")

#: `activate_version --apply --confirm` (learnlm_activate_rw).
ACTIVATION_ROLE_GRANTS = (
    _PREREQUISITES + _VERSION_READS + _reads("groups_versionactivation")
    + _USER_ID + _appends("groups_versionactivation")
    + (ACTIVATION_LOCK_GRANT,))

#: `judge0_ledger reconcile|abandon` (QP-G94 review G-08): an operator's
#: attributed decision on a Judge0 run of the Oracle/gate role or the
#: certification role — the two roles whose commands open runs. It reads the
#: run and its events and appends events; nothing else.
#:
#: GR-159 (QP-G95): the decision (and `show`) never needs a provider token,
#: so the list reads every event column EXCEPT `token` (column-level grant)
#: and `groups.judge0_ledger` reads through `Ledger(..., tokens=False)`,
#: which never selects it. A role holding only this list can show, reconcile
#: and abandon, and cannot read a token.
ALLOWED_LEDGER_OPERATOR_ROLES = ALLOWED_ORACLE_ROLES | ALLOWED_CERTIFY_ROLES
LEDGER_OPERATOR_GRANTS = (
    _PREREQUISITES
    + _reads("groups_judge0ledgerrun")
    + (f"GRANT SELECT ({', '.join(LEDGER_EVENT_PUBLIC_COLUMNS)}) ON "
       f"groups_judge0ledgerevent TO {{role}}",)
    + _appends("groups_judge0ledgerevent"))
#: Derived from the list (column-level SELECT per public column): a
#: table-level `has_table_privilege(SELECT)` is FALSE for a column grant.
LEDGER_OPERATOR_PROBE = privilege_probe(LEDGER_OPERATOR_GRANTS)
#: What neither ledger role may hold (both legitimately INSERT their own
#: evidence, so only the boundaries they share are listed): the question,
#: approvals, reviews and educational reviews, activations, the identity
#: mapping and any rewrite of the ledger itself.
LEDGER_OPERATOR_FORBIDDEN = (
    _QUESTION_WRITES
    + _deny("groups_questionapproval", "groups_questionreview",
            "groups_educationalreview", "groups_versionactivation")
    # The evidence the Oracle role appends: never rewritten or removed
    # (QP-G88 F-15: a list naming evidence forbids destroying it).
    + tuple((table, None, privilege)
            for table in ("groups_qualityrun", "groups_oracleexecution")
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"))
    + _IDENTITY_AND_LEDGER)

#: Per canonical command: (production role, complete grant list, the
#: privileges it WRITES). The write set is exact: a role built from the
#: list may hold no other INSERT/UPDATE/DELETE/TRUNCATE/TRIGGER/REFERENCES,
#: table- or column-level, on any table (proved exhaustively).
CANONICAL_COMMAND_GRANTS = {
    "version_record_canonical": (
        "learnlm_version_rw", VERSION_ROLE_GRANTS,
        frozenset({("groups_questionversion", "INSERT"),
                   ("groups_artifact", "INSERT"),
                   ("groups_questionversionartifact", "INSERT")})),
    # GR-155 (QP-G95): the legacy snapshot writer, same role and writes.
    "question_versions": (
        "learnlm_version_rw", QUESTION_VERSIONS_GRANTS,
        frozenset({("groups_questionversion", "INSERT"),
                   ("groups_artifact", "INSERT"),
                   ("groups_questionversionartifact", "INSERT")})),
    "certify_language": (
        "learnlm_certify_rw", CERTIFY_ROLE_GRANTS,
        frozenset({("groups_runtimeidentity", "INSERT"),
                   ("groups_runtimeobservation", "INSERT"),
                   ("groups_languagecertification", "INSERT"),
                   ("groups_certificationevidence", "INSERT")})
        | _LEDGER_WRITES),
    "oracle_execute": (
        "learnlm_oracle_rw", CANONICAL_ORACLE_EXECUTE_GRANTS,
        frozenset({("groups_oracleexecution", "INSERT")}) | _LEDGER_WRITES),
    "quality_gate": (
        "learnlm_oracle_rw", CANONICAL_QUALITY_RUN_GRANTS,
        frozenset({("groups_qualityrun", "INSERT")}) | _LEDGER_WRITES),
    "question_review": (
        "learnlm_approve_rw", CANONICAL_REVIEW_PREVIEW_GRANTS, frozenset()),
    "question_review_record": (
        "learnlm_approve_rw", CANONICAL_REVIEW_RECORD_GRANTS,
        frozenset({("groups_questionreview", "INSERT")})),
    "educational_review_record": (
        "learnlm_educate_rw", EDUCATIONAL_ROLE_GRANTS,
        frozenset({("groups_educationalreview", "INSERT")})),
    "question_approve": (
        "learnlm_approve_rw", CANONICAL_APPROVAL_GRANTS,
        frozenset({("groups_questionapproval", "INSERT")})),
    "activate_version": (
        "learnlm_activate_rw", ACTIVATION_ROLE_GRANTS,
        frozenset({("groups_versionactivation", "INSERT")})),
    "question_promote": (
        "learnlm_promote_rw", CANONICAL_PROMOTION_GRANTS,
        frozenset({("groups_question.trust_state", "UPDATE"),
                   ("groups_question.verified_language", "UPDATE"),
                   ("groups_questionapproval.promoted_at", "UPDATE"),
                   ("groups_questionapproval.promoted_by_id", "UPDATE")})),
    "question_status": (
        "learnlm_status_rw", CANONICAL_STATUS_GRANTS,
        frozenset({("groups_question.status", "UPDATE"),
                   ("groups_remediationaction", "INSERT")})),
    "question_trust_report": (
        "learnlm_census_ro", CANONICAL_TRUST_REPORT_GRANTS, frozenset()),
    # G-08: also run by learnlm_certify_rw (ALLOWED_LEDGER_OPERATOR_ROLES);
    # both roles' own lists already hold these grants (`_LEDGER`).
    "judge0_ledger": (
        "learnlm_oracle_rw", LEDGER_OPERATOR_GRANTS,
        frozenset({("groups_judge0ledgerevent", "INSERT")})),
}

#: Per canonical command: the complete privilege probe its production gate
#: should check (patch P2 in the QP-G94 Agent D report wires these in).
CANONICAL_COMMAND_PROBES = {
    name: privilege_probe(grants)
    for name, (_role, grants, _writes) in CANONICAL_COMMAND_GRANTS.items()}

#: The legacy-path lists each existing role keeps (proved by their own
#: tests on the legacy path). A production role = these + its canonical
#: lists. The Oracle role's reference/execution lines are the documented
#: P2.7 grant (docs/P2_7_ORACLE_WRITE_PATH.md).
ORACLE_LEGACY_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT SELECT, INSERT, UPDATE ON groups_referencesolution TO {role}",
    "GRANT SELECT, INSERT ON groups_oracleexecution TO {role}",
    # GR-200 (QP-G96): the D-core trigger on groups_oracleexecution reads
    # groups_questionversion, and a GENERIC plan checks that privilege on
    # every insert. Read only; stated where the INSERT is granted (the role
    # already held it through QUALITY_RUN_ROLE_GRANTS and the canonical
    # lists, so the production union is unchanged).
    "GRANT SELECT ON groups_questionversion TO {role}",
)
LEGACY_ROLE_GRANTS = {
    "learnlm_oracle_rw": ORACLE_LEGACY_ROLE_GRANTS + QUALITY_RUN_ROLE_GRANTS,
    "learnlm_census_ro": (),
    "learnlm_approve_rw": APPROVAL_ROLE_GRANTS + REVIEW_RECORD_ROLE_GRANTS,
    # Demotion (same role) files an action: ACTION_RECORDING_GRANTS.
    "learnlm_promote_rw": PROMOTION_ROLE_GRANTS + ACTION_RECORDING_GRANTS,
    "learnlm_status_rw": STATUS_ROLE_GRANTS,
}


def production_role_grants(role):
    """
    The COMPLETE production grant list of `role`, de-duplicated in order:
    its legacy lists, then every canonical command list it runs.
    """
    seen = []
    for grant in LEGACY_ROLE_GRANTS.get(role, ()):
        if grant not in seen:
            seen.append(grant)
    for owner, grants, _writes in CANONICAL_COMMAND_GRANTS.values():
        if owner == role:
            seen.extend(g for g in grants if g not in seen)
    return tuple(seen)


#: Superseded (see the header above): the union of every canonical SELECT.
CANONICAL_READ_GRANTS = tuple(sorted({
    grant for _role, grants, _w in CANONICAL_COMMAND_GRANTS.values()
    for grant in grants if grant.startswith("GRANT SELECT ON ")}))

# ═══════════════════════════════════════════════════════════════════════
# RESEED AUTHORITY (M2 P2.7h-17) — DESIGN ONLY. No role below exists on
# production; nothing here has been granted. These constants are the
# proposal, written as code so the tests can hold them to it.
# ═══════════════════════════════════════════════════════════════════════

#: The orchestrator's own authority. It coordinates the reseed and writes the
#: ledger — and that is ALL it can write. It holds no content authority of any
#: kind, so a compromised or buggy coordinator cannot alter a question, its
#: answers, its trust or its audit trail. Each stage is performed by the
#: existing role that already owns that column, invoked under its own alias.
ALLOWED_RESEED_ROLES = frozenset({"learnlm_reseed_rw"})

#: Statement GENERATION reuses the statement REPAIR role unchanged. Both write
#: exactly `content` and nothing else, so the privilege is already correct and
#: no new grant is proposed. What separates them is the command precondition
#: and the audit class, not the authority — see the two probes below, which
#: are deliberately identical and asserted to be so.
ALLOWED_STATEMENT_GENERATION_ROLES = ALLOWED_REMEDIATION_ROLES

#: Signature DECLARATION reuses the boilerplate role, for a reason worth
#: stating rather than assuming: PostgreSQL grants are per COLUMN, and both an
#: annotation repair and a signature declaration write the same column,
#: `boilerplate_code`. A dedicated role would therefore need identical grants
#: and would have an identical blast radius — it would separate credentials,
#: not capabilities. The separation that actually protects a published
#: question is the command's precondition, and that is where it is placed.
ALLOWED_SIGNATURE_ROLES = ALLOWED_BOILERPLATE_ROLES

#: Generation writes ONE column, the same one repair writes.
STATEMENT_GENERATION_PROBE = STATEMENT_REPAIR_PROBE
STATEMENT_GENERATION_FORBIDDEN = STATEMENT_REPAIR_FORBIDDEN

#: Declaring a signature writes ONE column, the same one an annotation repair
#: writes. `hidden_test_cases` is forbidden for the reason that motivates this
#: whole action class: the declared signature is what every hidden case is
#: bound against, so a role able to move both could redefine the question and
#: the answers together and leave them consistent with each other.
SIGNATURE_DECLARATION_PROBE = BOILERPLATE_REPAIR_PROBE
SIGNATURE_DECLARATION_FORBIDDEN = BOILERPLATE_REPAIR_FORBIDDEN

#: Writing the ledger writes ONE table.
RESEED_LEDGER_PROBE = (
    ("groups_reseedledger", None, "INSERT"),
    ("groups_reseedledger", "stage", "UPDATE"),
)

#: The ledger writer's deny-list, and the longest one in this module on
#: purpose. This role exists to record progress; every capability that could
#: turn a progress record into an authority is refused here.
RESEED_LEDGER_FORBIDDEN = (
    # Not one column of the question. The coordinator coordinates.
    ("groups_question", None, "INSERT"),
    ("groups_question", None, "DELETE"),
    ("groups_question", None, "TRUNCATE"),
    ("groups_question", "content", "UPDATE"),
    ("groups_question", "boilerplate_code", "UPDATE"),
    ("groups_question", "hidden_test_cases", "UPDATE"),
    ("groups_question", "hidden_wrapper_code", "UPDATE"),
    ("groups_question", "execution_contract_version", "UPDATE"),
    ("groups_question", "status", "UPDATE"),
    ("groups_question", "trust_state", "UPDATE"),
    # A ledger row must not be retargeted after it is created. Column-level
    # UPDATE is what makes "this row is about question N" permanent: the
    # writer may advance a row's stage forever and can never move it to a
    # different question or a different batch.
    ("groups_reseedledger", "question_id", "UPDATE"),
    ("groups_reseedledger", "batch_id", "UPDATE"),
    # Advancing is allowed; forgetting is not. A row that can be deleted is a
    # record that a question was touched and then un-recorded.
    ("groups_reseedledger", None, "DELETE"),
    ("groups_reseedledger", None, "TRUNCATE"),
    # No audit authority. The audit trail is written by the roles that
    # actually change something, under their own credentials. A coordinator
    # able to append actions could record work it never performed — which is
    # worse than no record, because it reads as evidence.
    ("groups_remediationaction", None, "INSERT"),
    ("groups_remediationaction", None, "UPDATE"),
    ("groups_remediationaction", None, "DELETE"),
    # Nothing in the trust chain.
    ("groups_questionapproval", None, "INSERT"),
    ("groups_questionapproval", None, "UPDATE"),
    ("groups_referencesolution", None, "INSERT"),
    ("groups_referencesolution", None, "UPDATE"),
    ("groups_oracleexecution", None, "INSERT"),
    ("groups_oracleexecution", None, "UPDATE"),
    # Nor the rollback path it depends on.
    ("groups_questionpreimage", None, "INSERT"),
    ("groups_questionpreimage", None, "UPDATE"),
    ("groups_questionpreimage", None, "DELETE"),
    ("groups_remediationbatch", None, "INSERT"),
    ("groups_remediationbatch", None, "UPDATE"),
    # Learner history is not the coordinator's business either.
    ("groups_codesubmission", None, "INSERT"),
    ("groups_codesubmission", None, "UPDATE"),
    ("groups_codesubmission", None, "DELETE"),
) + _IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE \
    + CANONICAL_EVIDENCE_DENY

#: The COMPLETE proposed grant list for `learnlm_reseed_rw`.
#:
#: No sequence grant: `groups_reseedledger.id` is GENERATED BY DEFAULT AS
#: IDENTITY, so INSERT alone supplies it — the same finding that removed a
#: sequence grant from the approval role. A minimality test proves every line
#: here is load-bearing.
RESEED_ROLE_GRANTS = (
    "GRANT CONNECT ON DATABASE {database} TO {role}",
    "GRANT USAGE ON SCHEMA public TO {role}",
    # Read-only on everything it coordinates: it must be able to SEE whether a
    # stage is already done, and never to do it.
    "GRANT SELECT ON groups_question TO {role}",
    "GRANT SELECT ON groups_remediationbatch TO {role}",
    "GRANT SELECT, INSERT ON groups_reseedledger TO {role}",
    "GRANT UPDATE (stage, last_error, attempts, updated_at) "
    "ON groups_reseedledger TO {role}",
)

#: Tables the reseed authoring PRECONDITIONS must read (M2 P2.7h-30).
#:
#: `reseed_authoring.stub_blockers` proves a question carries no grading truth
#: by querying `QuestionApproval` and `OracleExecution`. Every authoring
#: command runs it before it writes, so every authoring role needs SELECT on
#: both — and none of them had it.
#:
#: ── Why no test caught this ─────────────────────────────────────────────
#:
#: `gate_write_privilege` probes what a command WRITES. Nothing probed what
#: its preconditions READ. And every command test passes `--local`, where the
#: throwaway database is owned by a role holding everything, so the narrow
#: production roles were never the ones executing `stub_blockers`.
#:
#: It surfaced in the Phase 16 dry run — the first time an authoring command
#: was pointed at production under its own role. The dry run is why it cost a
#: refusal instead of a half-written pilot.
#:
#: These are SELECT only. They widen no write authority: these roles already
#: read `groups_question`, which carries status and trust_state, so knowing
#: whether an approval row exists is strictly less than they can already see.
RESEED_AUTHORING_READS = (
    "groups_questionapproval",
    "groups_oracleexecution",
)

#: The roles that run `stub_blockers` and therefore need those reads.
RESEED_AUTHORING_ROLES = (
    "learnlm_remediate_rw",      # reseed_statement
    "learnlm_boilerplate_rw",    # declare_signature
    "learnlm_contract_rw",       # reseed_contract
)

RESEED_AUTHORING_READ_GRANTS = tuple(
    f"GRANT SELECT ON {table} TO {{role}}"
    for table in RESEED_AUTHORING_READS
)


#: Every captured column, for deriving a rollback's forbidden list.
CAPTURED_COLUMNS = ("content", "status", "trust_state",
                    "execution_contract_version", "boilerplate_code",
                    "hidden_wrapper_code", "hidden_test_cases")


def rollback_privileges(required_writes):
    """
    (required, forbidden) for a rollback that will write `required_writes`.

    Derived from the data rather than fixed: restoring q266's answer form needs
    UPDATE on `hidden_test_cases` and must NOT be permitted to touch a statement
    or a contract, while restoring a statement repair needs `content` and must
    not touch the keys. Everything captured but not being restored is forbidden,
    so an over-granted role is refused rather than quietly used.
    """
    writing = {column for _table, column, _privilege in required_writes}
    forbidden = [("groups_question", None, "INSERT"),
                 ("groups_question", None, "DELETE"),
                 ("groups_question", None, "TRUNCATE")]
    forbidden.extend(("groups_question", column, "UPDATE")
                     for column in CAPTURED_COLUMNS if column not in writing)
    forbidden.extend(_IDENTITY_AND_LEDGER + VERSION_ACTIVATION_IMMUTABLE
                     + CANONICAL_EVIDENCE_DENY)
    return tuple(required_writes), tuple(forbidden)


def _has_privilege(cursor, table, column, privilege):
    """Column privilege when a column is named, table privilege otherwise."""
    if column is None:
        cursor.execute("select has_table_privilege(current_user, %s, %s)",
                       [table, privilege])
    else:
        cursor.execute(
            "select has_column_privilege(current_user, %s, %s, %s)",
            [table, column, privilege])
    return cursor.fetchone()[0]


def gate_write_privilege(alias, required=None, forbidden=()):
    """
    The role can perform exactly the operation about to be performed — and
    cannot perform the ones it must not.

    ── Why this is parameterised by OPERATION and not by table ─────────────

    An earlier version took a table and defaulted the privilege to INSERT,
    because it was written for capture. Remediation reused it with the table
    swapped, so a statement repair demanded INSERT on `groups_question` — a
    privilege it neither needs nor should ever hold. The role was correct and
    the gate was wrong, and it failed in the safe direction only by luck.

    Naming the (table, column, privilege) triple removes the guess: the gate
    asks the database whether the exact write will be permitted.

    `has_column_privilege` for column-scoped grants: a table-level check
    cannot distinguish "UPDATE on content" from "UPDATE on everything".
    (QP-G95 correction: `has_table_privilege` is FALSE for a role holding a
    write on only some columns, so a table-level FORBIDDEN entry for INSERT
    or UPDATE is additionally checked with `has_any_column_privilege`.)

    `forbidden` turns the written contract into an enforced one: a role granted
    more than its operation needs is refused, rather than quietly used.
    """
    required = required or CAPTURE_PROBE
    with connections[alias].cursor() as cursor:
        for table, column, privilege in required:
            if not _has_privilege(cursor, table, column, privilege):
                target = f"{table}.{column}" if column else table
                raise GateFailure(
                    f"the connected role cannot {privilege} on {target}. "
                    f"Refusing before starting rather than failing part-way "
                    f"through.")

        excess = []
        for table, column, privilege in forbidden:
            if _has_privilege(cursor, table, column, privilege):
                excess.append(f"{privilege} on "
                              f"{table + '.' + column if column else table}")
            elif column is None and privilege in ("INSERT", "UPDATE"):
                # QP-G95 (found by test_qpg95_writer_gates): PostgreSQL's
                # has_table_privilege is FALSE for a role holding INSERT or
                # UPDATE on only SOME columns, so a table-level deny entry
                # never saw a column grant — e.g. `UPDATE (status) ON
                # groups_question` passed every "no write on the question"
                # deny-list. A forbidden table-level write now also refuses
                # ANY column-level grant of it (as gate_no_write_privilege
                # already did, QP-G92 F-D2).
                cursor.execute("select has_any_column_privilege("
                               "current_user, %s, %s)", [table, privilege])
                if cursor.fetchone()[0]:
                    excess.append(f"{privilege} on {table} (column-level)")
    if excess:
        raise GateFailure(
            f"the connected role holds privileges this operation must not "
            f"have: {', '.join(excess)}. Refusing: a role that can do more "
            f"than the operation needs makes the narrow grant decorative.")
    return True


def gate_no_write_privilege(alias, forbidden):
    """
    The role can perform NONE of `forbidden`. No required privilege at all.

    A separate entry point rather than `gate_write_privilege(required=())`,
    because that function reads `required or CAPTURE_PROBE` — so an empty
    tuple silently becomes "must be able to INSERT a pre-image", and a
    read-only caller asking to be checked for excess would be refused for
    lacking a write it must never hold. The same shape of bug the
    `gate_write_privilege` docstring describes, one caller further on.
    """
    def holds(cursor, table, column, privilege):
        if _has_privilege(cursor, table, column, privilege):
            return True
        # A column-level INSERT/UPDATE grant is a write privilege too, and
        # has_table_privilege does not see it (QP-G92 F-D2). Scoped to this
        # read-only gate: the column-scoped writers keep their own checks.
        if column is None and privilege in ("INSERT", "UPDATE"):
            cursor.execute("select has_any_column_privilege(current_user, "
                           "%s, %s)", [table, privilege])
            return bool(cursor.fetchone()[0])
        return False

    with connections[alias].cursor() as cursor:
        excess = [f"{privilege} on "
                  f"{table + '.' + column if column else table}"
                  for table, column, privilege in forbidden
                  if holds(cursor, table, column, privilege)]
    if excess:
        raise GateFailure(
            f"this operation must hold no write privilege, but the connected "
            f"role holds: {', '.join(sorted(excess))}")


def gate_canonical_writer(alias, command, *, allowed, forbidden):
    """
    GR-155 (QP-G95): the production gate of a canonical writer that used to
    refuse production outright (version_record_canonical, question_versions
    --apply, certify_language --runner judge0, educational_review_record).

    On production: the connected role must be on `allowed` (an allow-list,
    so an unreviewed role is refused by default), hold EVERY table privilege
    of the command's proved grant list (`CANONICAL_COMMAND_PROBES[command]`,
    reads included, so a missing SELECT is refused here and not after a
    write or a billed request) and NONE of `forbidden`. Elsewhere: the same
    complete probe, without the role and deny checks (a local database is
    owned by whatever role that instance uses; see `run_gates`).

    Called BEFORE anything is read for the operation, written, or sent to a
    provider. Raises GateFailure; returns the target's identity.
    """
    identity = describe_target(alias)
    probe = CANONICAL_COMMAND_PROBES[command]
    if identity["is_production"]:
        try:
            gate_writing_role(alias, allowed=allowed)
            gate_write_privilege(alias, required=probe, forbidden=forbidden)
        except GateFailure as exc:
            raise GateFailure(f"{command} refused on production: {exc}") \
                from exc
    else:
        gate_write_privilege(alias, required=probe)
    return identity


def require_confirmation(confirmed, action, identity):
    """
    Explicit per-command confirmation for a production write.

    Deliberately not a shared `--yes`: the operator confirms THIS action on
    THIS database, and the flag name says which.
    """
    if identity["is_production"] and not confirmed:
        raise GateFailure(
            f"refusing to {action} against production database "
            f"{identity['database']!r} without --confirm. Re-run with "
            f"--confirm once the plan above is what you intend.")
    return True


def run_gates(alias, operator_name, *, action, confirmed, require_production,
              needs_write, allowed_roles=None, required_privileges=None,
              forbidden_privileges=()):
    """
    Every gate, in order, before anything is written.

    Returns (operator, identity). Raises `GateFailure` otherwise — and a raise
    means nothing has been written, because every gate runs first.
    """
    try:
        operator = resolve_operator(operator_name, alias)
    except GateFailure:
        raise
    except CommandError as exc:
        raise GateFailure(str(exc)) from exc
    identity = gate_production_target(alias, require_production=require_production)
    if needs_write:
        # The ALLOW-list applies to production only. On a local or test
        # database the connected role is whatever that throwaway instance
        # uses, and demanding the production capture role there would make the
        # gates untestable — which is how gates end up unverified.
        # `gate_write_privilege` still runs everywhere: it asks whether this
        # connection can actually do the work, which is true regardless.
        # The least-privilege contract is a PRODUCTION property. A local test
        # database is owned by whatever role that throwaway instance uses —
        # usually one holding everything — so demanding the narrow grant there
        # would make the gates untestable, which is how gates end up
        # unverified. The `forbidden` check is still exercised directly against
        # purpose-made roles in `test_remediation_role_contract`.
        #
        # `required` runs EVERYWHERE: "can this connection do the work" is a
        # fair question on any database.
        if identity["is_production"]:
            gate_writing_role(alias, allowed=allowed_roles)
            gate_write_privilege(alias, required=required_privileges,
                                 forbidden=forbidden_privileges)
        else:
            gate_write_privilege(alias, required=required_privileges)
        require_confirmation(confirmed, action, identity)
    return operator, identity


def render_identity(command, identity, operator):
    """The header every command prints. No password, no connection string."""
    write = command.stdout.write
    write(f"  database        {identity['database']}")
    write(f"  role            {identity['role']}")
    write(f"  server          {identity['server_version']}")
    write(f"  production      {identity['is_production']}")
    write(f"  operator        {operator.username}")


# ═══════════════════════════════════════════════════════════════════════
# GR-159 (QP-G95 review M-1): the provider token is denied to every
# writing role that does not drive billed runs
# ═══════════════════════════════════════════════════════════════════════

#: Only `LEDGER_TOKEN_ROLES` (certify, oracle) may read a Judge0 token. The
#: lists of every other writing role name it, so a role over-granted (e.g.
#: by production default privileges, §3.1 of PRODUCTION_ROLES_AND_GRANTS)
#: fails its production gate instead of passing silently. Appended here,
#: after every list is defined; no proved list holds it, so no list changes.
LEDGER_TOKEN_DENY = (("groups_judge0ledgerevent", "token", "SELECT"),)

VERSION_RECORD_FORBIDDEN = VERSION_RECORD_FORBIDDEN + LEDGER_TOKEN_DENY
EDUCATIONAL_REVIEW_FORBIDDEN = EDUCATIONAL_REVIEW_FORBIDDEN + LEDGER_TOKEN_DENY
APPROVAL_FORBIDDEN = APPROVAL_FORBIDDEN + LEDGER_TOKEN_DENY
REVIEW_RECORD_FORBIDDEN = APPROVAL_FORBIDDEN
ACTIVATION_FORBIDDEN = ACTIVATION_FORBIDDEN + LEDGER_TOKEN_DENY
PROMOTION_FORBIDDEN = PROMOTION_FORBIDDEN + LEDGER_TOKEN_DENY
STATUS_TRANSITION_FORBIDDEN = STATUS_TRANSITION_FORBIDDEN + LEDGER_TOKEN_DENY
