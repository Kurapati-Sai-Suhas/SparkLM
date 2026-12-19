"""
QP-G95 lead: regressions for the independent review of the integrated tree
(Agent D, D_review.md). Each test fails on the reviewed tree.

  M-1  no non-token writing role may hold SELECT on the Judge0 token: an
       over-granted role fails its production gate (GR-159);
  M-4  the canary never lets libpq's own environment (PGHOSTADDR, PGSERVICE,
       PGOPTIONS, ...) steer its connections behind the loopback guard.
  N-11 (lead mutation): the GR-160 learner gate fails CLOSED when deciding
       itself fails.
"""
import types

import importlib.util
import os
import pathlib

import pytest
from django.conf import settings

from groups.management.commands import _preimage_ops as ops
from groups.test_qpg94_grants_support import service_login

TOKEN = ("groups_judge0ledgerevent", "token", "SELECT")

#: role -> (a command it runs, the deny-list its production gate checks)
NON_TOKEN_ROLES = {
    "learnlm_version_rw": ("version_record_canonical",
                           "VERSION_RECORD_FORBIDDEN"),
    "learnlm_educate_rw": ("educational_review_record",
                           "EDUCATIONAL_REVIEW_FORBIDDEN"),
    "learnlm_approve_rw": ("question_approve", "APPROVAL_FORBIDDEN"),
    "learnlm_activate_rw": ("activate_version", "ACTIVATION_FORBIDDEN"),
    "learnlm_promote_rw": ("question_promote", "PROMOTION_FORBIDDEN"),
    "learnlm_status_rw": ("question_status", "STATUS_TRANSITION_FORBIDDEN"),
}


def test_every_non_token_deny_list_names_the_token():
    for _role, (_command, deny) in NON_TOKEN_ROLES.items():
        assert TOKEN in getattr(ops, deny), deny
    assert TOKEN in ops.REVIEW_RECORD_FORBIDDEN
    # The roles that resume billed runs need the token: never denied it.
    for deny in ("CERTIFY_FORBIDDEN", "ORACLE_FORBIDDEN",
                 "QUALITY_RUN_FORBIDDEN", "LEDGER_OPERATOR_FORBIDDEN"):
        assert TOKEN not in getattr(ops, deny), deny


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("role", sorted(NON_TOKEN_ROLES))
def test_an_over_granted_role_that_can_read_the_token_fails_its_gate(role):
    command, deny_name = NON_TOKEN_ROLES[role]
    deny = getattr(ops, deny_name)
    probe = ops.CANONICAL_COMMAND_PROBES[command]
    grants = ops.production_role_grants(role)
    # The proved list passes its gate ...
    with service_login(grants, "m1ok") as (alias, _service, _person):
        assert ops.gate_write_privilege(alias, required=probe,
                                        forbidden=deny)
    # ... and the same list plus a ledger read (the default-privileges
    # hazard) is refused, table-level and column-level alike.
    for extra in ("GRANT SELECT ON groups_judge0ledgerevent TO {role}",
                  "GRANT SELECT (token) ON groups_judge0ledgerevent "
                  "TO {role}"):
        with service_login(grants + (extra,), "m1") as (alias, _s, _p):
            with pytest.raises(ops.GateFailure, match="token"):
                ops.gate_write_privilege(alias, required=probe,
                                         forbidden=deny)


def _campaign():
    script = pathlib.Path(settings.BASE_DIR) / "scripts" / \
        "qpg95_canary_campaign.py"
    spec = importlib.util.spec_from_file_location("qpg95_canary_m4", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_canary_clears_libpq_redirection_variables():
    campaign = _campaign()
    import dotenv
    import dotenv.main

    saved_env = dict(os.environ)
    saved = (dotenv.load_dotenv, dotenv.main.load_dotenv)
    planted = {"PGHOSTADDR": "10.9.8.7", "PGSERVICE": "elsewhere",
               "PGOPTIONS": "-c role=learnlm_census_ro"}
    try:
        os.environ.update(planted)
        args = campaign.parse_args(["plan", "--db", "learnlm_g95_canary"])
        blanked = campaign.isolate_environment(args, live=False)
        for name in planted:
            assert name not in os.environ, name
            assert name in blanked, name
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        dotenv.load_dotenv, dotenv.main.load_dotenv = saved


def test_the_canary_checks_the_server_address_it_reached():
    source = (pathlib.Path(settings.BASE_DIR) / "scripts" /
              "qpg95_canary_campaign.py").read_text(encoding="utf-8")
    body = source.split("def verify_campaign_target", 1)[1].split(
        "\ndef ", 1)[0]
    assert "_connected_address(" in body
    assert "_address_is_local(" in body


@pytest.mark.parametrize("address,local", [
    ("127.0.0.1", True), ("::1", True), ("localhost", True),
    ("/var/run/postgresql", True), ("10.9.8.7", False),
    ("ep-x.us-east-2.aws.neon.tech", False), (None, False), ("", False)])
def test_the_canary_address_rule(address, local):
    assert _campaign()._address_is_local(address) is local


@pytest.mark.django_db
def test_the_connected_address_of_the_test_database_is_loopback():
    from django.db import connection

    campaign = _campaign()
    assert campaign._address_is_local(campaign._connected_address(connection))


def test_the_learner_wrapper_gate_fails_closed_when_deciding_fails(
        monkeypatch):
    """Mutation N-11 survived: nothing forced an error inside the GR-160
    predicate. An exception while deciding must refuse, never admit."""
    from groups import services

    question = types.SimpleNamespace(
        pk=1, hidden_wrapper_code={"python": services.GENERIC_PYTHON_WRAPPER})
    assert services.learner_wrapper_refusal(question, "python") is None

    def broken(language):
        raise RuntimeError("digest store unavailable")

    monkeypatch.setattr(services, "generated_wrapper_digests", broken)
    assert services.learner_wrapper_refusal(question, "python") == \
        services.LEARNER_HARNESS_NOT_REVIEWED
