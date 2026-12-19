"""
QP-G95 Agent A (GR-155): the four writers that refused production outright
now pass real production gates.

    version_record_canonical --apply     learnlm_version_rw
    question_versions --apply            learnlm_version_rw
    certify_language --runner judge0 --record / --resume
                                         learnlm_certify_rw
    educational_review_record --confirm  learnlm_educate_rw

Every test runs the REAL management command over a REAL non-superuser login
(NOLOGIN service role holding exactly the list under test; NOINHERIT person
login connecting with `-c role=<service>`; `test_qpg94_grants_support`), in
PRODUCTION mode: the test database is named production for the call and the
command's production allow-list names the test's service role.

For each writer:

  * SUFFICIENT: with exactly its `CANONICAL_COMMAND_GRANTS` list it succeeds
    through the production gates, writing through the non-default alias;
  * MINIMAL, GATED: with any single table grant removed it is refused by the
    gate (`GateFailure`) and every table is byte-identical afterwards — for
    certification, before ANY request to the (fake) provider;
  * OVER-GRANTED: one extra forbidden privilege is refused by the gate;
  * WRONG ROLE: a role outside the allow-list is refused, even holding every
    grant; another writer's role is refused;
  * dry runs / plans stay read-only and allowed; the local stand-in runner is
    never run on production (D3); the three-person rule still refuses.

Judge0 is Agent B's in-process FAKE (`requests` is a tripwire): a test
double, not Judge0, and nothing here is Judge0 evidence.
"""

import contextlib
import json

import pytest

from groups.management.commands import _preimage_ops as ops
from groups.models import EducationalReview, QuestionVersion
from groups import test_qpg94_grants_canonical as _g94
from groups.test_qpg90_canonical_lifecycle import add_reference
from groups.test_qpg94_grants_canonical import (
    CERT_BUDGET, RUBRIC, STAGE, Ctx, build_chain_until, run_cmd, wrote,
)
from groups.test_qpg94_grants_support import (
    UNTESTABLE, database_name, held_writes, service_login,
    state_fingerprint,
)

# Fixtures, re-exported by attribute so pytest finds them here.
people = _g94.people
question = _g94.question
fake = _g94.fake
judge0_env = _g94.judge0_env
local = _g94.local
no_network = _g94.no_network          # autouse: requests is a tripwire

pytestmark = pytest.mark.django_db(transaction=True)


# ═════════════════════════════════════════════════════════════
# The four writers
# ═════════════════════════════════════════════════════════════

def s_question_versions(ctx, alias, prod):
    run_cmd("question_versions", "--question", ctx.question.pk, "--apply",
            "--operator", ctx.who("author"), "--alias", alias)
    ctx.version = QuestionVersion.objects.filter(
        question=ctx.question).latest("number")


def s_educate_revise(ctx, alias, prod):
    run_cmd("educational_review_record", "--version", ctx.version.pk,
            "--operator", ctx.who("educator"), "--decision", "revise",
            "--rubric", json.dumps(RUBRIC), "--notes", "g95a: rework it",
            "--confirm", "--alias", alias)


#: writer -> (stage, allow-list attribute, deny-list, chain stage it
#: follows). `question_versions` is the first write of a question's life.
WRITERS = {
    "version_record_canonical": (STAGE["version_record_canonical"],
                                 "ALLOWED_VERSION_ROLES",
                                 "VERSION_RECORD_FORBIDDEN",
                                 "version_record_canonical"),
    "question_versions": (s_question_versions, "ALLOWED_VERSION_ROLES",
                          "VERSION_RECORD_FORBIDDEN",
                          "version_record_canonical"),
    "certify_language": (STAGE["certify_language"], "ALLOWED_CERTIFY_ROLES",
                         "CERTIFY_FORBIDDEN", "certify_language"),
    "educational_review_record": (STAGE["educational_review_record"],
                                  "ALLOWED_EDUCATIONAL_ROLES",
                                  "EDUCATIONAL_REVIEW_FORBIDDEN",
                                  "educational_review_record"),
}
NAMES = sorted(WRITERS)


def setup(name, question, people, tmp_path):
    ctx = Ctx(question, people, tmp_path)
    build_chain_until(WRITERS[name][3], ctx)
    if name == "certify_language":
        add_reference(ctx.question, ctx.people, "python")
    return ctx


@contextlib.contextmanager
def production(allow_attribute, service):
    """For one call: the test database IS production and the allow-list
    `allow_attribute` names exactly `service` (None: left as shipped)."""
    patched = [("PRODUCTION_DATABASE", database_name())]
    if service is not None:
        patched.append((allow_attribute, frozenset({service})))
    saved = [(attribute, getattr(ops, attribute)) for attribute, _v in patched]
    try:
        for attribute, value in patched:
            setattr(ops, attribute, value)
        yield
    finally:
        for attribute, value in saved:
            setattr(ops, attribute, value)


def grants_of(name):
    return ops.CANONICAL_COMMAND_GRANTS[name][1]


def attempt(name, ctx, grants, tag, *, allow=True, stage=None):
    """Run `name` in production mode under a login built from `grants`.
    Returns the exception raised, or None."""
    stage = stage or WRITERS[name][0]
    with service_login(grants, tag) as (alias, service, _person):
        with production(WRITERS[name][1], service if allow else None):
            try:
                stage(ctx, alias, True)
            except Exception as exc:          # noqa: BLE001 — asserted
                return exc
    return None


def calls(fake_):
    return len(fake_.calls)


def wrote_writer(name, ctx):
    if name == "question_versions":
        return QuestionVersion.objects.filter(
            question=ctx.question,
            origin=QuestionVersion.ORIGIN_LEGACY_SNAPSHOT).exists()
    return wrote(name, ctx)


# ═════════════════════════════════════════════════════════════
# Sufficient, minimal (gated), over-granted, wrong role
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("name", NAMES)
def test_succeeds_in_production_with_exactly_its_list(name, question, people,
                                                      tmp_path, fake):
    ctx = setup(name, question, people, tmp_path)
    error = attempt(name, ctx, grants_of(name), "ok")
    assert error is None, repr(error)
    assert wrote_writer(name, ctx), name
    if name in ("version_record_canonical", "question_versions"):
        # Written THROUGH the service alias, attributed to the operator
        # resolved on `default` (QP-G94 P1: created_by_id, not the object).
        latest = QuestionVersion.objects.filter(
            question=ctx.question).latest("number")
        assert latest.created_by_id == people["author"].pk
    if name == "certify_language":
        assert fake.posts > 0


@pytest.mark.parametrize("name", NAMES)
def test_every_single_missing_grant_is_refused_by_the_gate_first(
        name, question, people, tmp_path, fake):
    ctx = setup(name, question, people, tmp_path)
    grants = grants_of(name)
    dropped_lines = [g for g in grants if not g.startswith(UNTESTABLE)]
    assert dropped_lines
    posts_after_setup = fake.posts      # the chain on `default` used it
    for dropped in dropped_lines:
        before, requests_before = state_fingerprint(), calls(fake)
        error = attempt(name, ctx, [g for g in grants if g != dropped], "min")
        assert isinstance(error, ops.GateFailure), (dropped, repr(error))
        assert "cannot" in str(error), (dropped, str(error))
        assert state_fingerprint() == before, dropped
        # Certification: refused before ANY provider request (POST or GET).
        assert calls(fake) == requests_before, dropped
    assert fake.posts == posts_after_setup


#: One privilege each writer must never hold, per class of harm.
EXTRA = {
    "version_record_canonical": (
        "GRANT UPDATE ON groups_questionversion TO {role}",
        "GRANT TRUNCATE ON groups_judge0ledgerevent TO {role}",
        "GRANT INSERT ON groups_operatoridentity TO {role}",
        "GRANT UPDATE (status) ON groups_question TO {role}"),
    "question_versions": (
        "GRANT DELETE ON groups_artifact TO {role}",
        "GRANT INSERT ON groups_languagecertification TO {role}"),
    "certify_language": (
        "GRANT UPDATE ON groups_languagecertification TO {role}",
        "GRANT DELETE ON groups_judge0ledgerevent TO {role}",
        "GRANT INSERT ON groups_versionactivation TO {role}",
        "GRANT UPDATE ON groups_operatoridentitypolicy TO {role}"),
    "educational_review_record": (
        "GRANT UPDATE ON groups_educationalreview TO {role}",
        "GRANT INSERT ON groups_questionapproval TO {role}",
        "GRANT INSERT ON groups_questionreview TO {role}",
        "GRANT DELETE ON groups_operatoridentity TO {role}"),
}


@pytest.mark.parametrize("name", NAMES)
def test_an_over_granted_role_is_refused(name, question, people, tmp_path,
                                         fake):
    ctx = setup(name, question, people, tmp_path)
    requests_after_setup = calls(fake)
    for extra in EXTRA[name]:
        before = state_fingerprint()
        error = attempt(name, ctx, grants_of(name) + (extra,), "over")
        assert isinstance(error, ops.GateFailure), (extra, repr(error))
        assert "must not" in str(error), (extra, str(error))
        assert state_fingerprint() == before, extra
    assert calls(fake) == requests_after_setup


#: Each writer's role is refused for every OTHER writer.
OTHER_ROLE = {
    "version_record_canonical": "educational_review_record",
    "question_versions": "certify_language",
    "certify_language": "version_record_canonical",
    "educational_review_record": "question_approve",
}


@pytest.mark.parametrize("name", NAMES)
def test_a_role_outside_the_allow_list_is_refused(name, question, people,
                                                  tmp_path, fake):
    ctx = setup(name, question, people, tmp_path)
    before, requests_after_setup = state_fingerprint(), calls(fake)
    # Every grant, but the allow-list names only the real production role.
    error = attempt(name, ctx, grants_of(name), "wr", allow=False)
    assert isinstance(error, ops.GateFailure), repr(error)
    assert "not an authorized role" in str(error)
    # Another writer's complete list, allowed for THAT writer only.
    other = ops.CANONICAL_COMMAND_GRANTS[OTHER_ROLE[name]][1]
    error = attempt(name, ctx, other, "oth", allow=False)
    assert isinstance(error, ops.GateFailure), repr(error)
    assert state_fingerprint() == before
    assert calls(fake) == requests_after_setup


# ═════════════════════════════════════════════════════════════
# What the gates must not change
# ═════════════════════════════════════════════════════════════

def test_dry_runs_and_plans_stay_read_only_on_production(question, people,
                                                         tmp_path, fake):
    ctx = setup("version_record_canonical", question, people, tmp_path)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(_g94.spec_json()), encoding="utf-8")
    before = state_fingerprint()
    with service_login(grants_of("version_record_canonical"), "dry") as (
            alias, service, _person):
        with production("ALLOWED_VERSION_ROLES", service):
            out = run_cmd("version_record_canonical", "--question",
                          ctx.question.pk, "--spec", path, "--operator",
                          ctx.who("author"), "--alias", alias)
            assert "DRY RUN" in out
            out = run_cmd("question_versions", "--question", ctx.question.pk,
                          "--alias", alias)
            assert "would create" in out
    assert state_fingerprint() == before

    ctx = setup("certify_language", question, people, tmp_path)
    before, requests_after_setup = state_fingerprint(), calls(fake)
    with service_login(grants_of("certify_language"), "plan") as (
            alias, service, _person):
        with production("ALLOWED_CERTIFY_ROLES", service):
            out = run_cmd("certify_language", "--version", ctx.version.pk,
                          "--language", "python", "--operator",
                          ctx.who("author"), "--runner", "judge0",
                          "--plan-only", "--alias", alias)
            assert "PLAN ONLY" in out
            out = run_cmd("certify_language", "--version", ctx.version.pk,
                          "--language", "python", "--operator",
                          ctx.who("author"), "--runner", "judge0",
                          "--max-submissions", CERT_BUDGET, "--alias", alias)
            assert "DRY RUN" in out
    assert state_fingerprint() == before
    assert calls(fake) == requests_after_setup


def test_the_local_stand_in_runner_is_never_run_on_production(
        question, people, tmp_path, fake):
    ctx = setup("certify_language", question, people, tmp_path)
    before = state_fingerprint()
    for extra in ((), ("--record",)):
        with service_login(grants_of("certify_language"), "loc") as (
                alias, service, _person):
            with production("ALLOWED_CERTIFY_ROLES", service):
                with pytest.raises(Exception, match="D3"):
                    run_cmd("certify_language", "--version", ctx.version.pk,
                            "--language", "python", "--operator",
                            ctx.who("author"), "--runner", "local", *extra,
                            "--alias", alias)
    assert state_fingerprint() == before


def test_question_versions_apply_on_production_needs_an_operator(
        question, people, tmp_path):
    ctx = setup("question_versions", question, people, tmp_path)
    before = state_fingerprint()
    with service_login(grants_of("question_versions"), "nop") as (
            alias, service, _person):
        with production("ALLOWED_VERSION_ROLES", service):
            with pytest.raises(Exception, match="--operator"):
                run_cmd("question_versions", "--question", ctx.question.pk,
                        "--apply", "--alias", alias)
    assert state_fingerprint() == before


def test_the_three_person_rule_still_refuses_in_production(
        question, people, tmp_path, fake):
    """The technical reviewer may not ACCEPT educationally — even through a
    correctly granted educational role on production."""
    ctx = setup("educational_review_record", question, people, tmp_path)
    before = state_fingerprint()

    def as_reviewer(ctx_, alias, prod):
        run_cmd("educational_review_record", "--version", ctx_.version.pk,
                "--operator", ctx_.who("reviewer"), "--decision", "accept",
                "--rubric", json.dumps(RUBRIC), "--confirm", "--alias", alias)

    error = attempt("educational_review_record", ctx,
                    grants_of("educational_review_record"), "3p",
                    stage=as_reviewer)
    assert error is not None and "refusing" in str(error), repr(error)
    assert not isinstance(error, ops.GateFailure)
    assert state_fingerprint() == before


def test_an_educational_objection_records_in_production(question, people,
                                                        tmp_path, fake):
    """REVISE takes the same gate and its follow-up (the question's state)
    is readable by the role: nothing fails after the row is written."""
    ctx = setup("educational_review_record", question, people, tmp_path)
    error = attempt("educational_review_record", ctx,
                    grants_of("educational_review_record"), "rev",
                    stage=s_educate_revise)
    assert error is None, repr(error)
    assert EducationalReview.objects.filter(
        version=ctx.version,
        decision=EducationalReview.DECISION_REVISE).exists()


# ═════════════════════════════════════════════════════════════
# Structure
# ═════════════════════════════════════════════════════════════

def test_question_versions_has_its_own_proved_list():
    role, grants, writes = ops.CANONICAL_COMMAND_GRANTS["question_versions"]
    assert role == "learnlm_version_rw"
    assert writes == ops.CANONICAL_COMMAND_GRANTS[
        "version_record_canonical"][2]
    with service_login(grants, "qvw") as (_alias, service, _person):
        assert held_writes(service) == set(writes)


@pytest.mark.parametrize("name", NAMES)
def test_the_production_gate_reads_the_allow_list_and_the_full_probe(name):
    """Structural companion of the behavioural tests: the command consults
    its allow-list, its deny-list and the COMPLETE derived probe, and no
    blanket production refusal is left."""
    import inspect

    from groups.test_qpg94_grants_canonical import command_module

    source = inspect.getsource(command_module(name))
    _stage, allow, deny, _chain = WRITERS[name]
    assert f"ops.{allow}" in source
    assert f"ops.{deny}" in source
    assert "CANONICAL_COMMAND_PROBES" in source or \
        "gate_canonical_writer" in source
    for text in ("no role probe yet", "no educational-review role exists",
                 "refused on production until", "during D-core Phases 0-4"):
        assert text not in source, text


# ═════════════════════════════════════════════════════════════
# D-01 (Agent D, GR-154): every decision locks the identical-content set
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("decision", ["reject", "revise", "accept"])
def test_every_educational_decision_locks_its_identical_content_siblings(
        decision, question, people, tmp_path, fake, monkeypatch):
    """Another session holds the 47033 lock of a SIBLING (identical content)
    version. Every decision — not only ACCEPT — must wait for it, so under a
    short lock_timeout it is refused and nothing is written. Before D-01 a
    REJECT/REVISE locked only its own version (0065 trigger) and went
    through."""
    import copy

    from django.db import DEFAULT_DB_ALIAS, connections
    from django.db.utils import load_backend

    from groups import authoring_evidence

    ctx = setup("educational_review_record", question, people, tmp_path)
    sibling = 2_000_000_000                       # a version id never used
    real = authoring_evidence.same_content_version_ids
    monkeypatch.setattr(
        authoring_evidence, "same_content_version_ids",
        lambda version_id, using=None: set(real(version_id, using=using))
        | {sibling})
    settings = copy.deepcopy(connections[DEFAULT_DB_ALIAS].settings_dict)
    # A dedicated, NON-pooled session: a pooled one would hand its session
    # lock back to the pool on close.
    settings["OPTIONS"] = {k: v for k, v in (settings.get("OPTIONS") or {})
                           .items() if k != "pool"}
    settings["CONN_MAX_AGE"] = 0
    other = load_backend(settings["ENGINE"]).DatabaseWrapper(settings,
                                                             "g95a_holder")
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s, %s)",
                           [authoring_evidence.EDUCATIONAL_LOCK_NAMESPACE,
                            sibling])
        before = state_fingerprint()
        with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
            cursor.execute("SET lock_timeout = '300ms'")
        try:
            with pytest.raises(Exception, match="lock timeout"):
                run_cmd("educational_review_record", "--version",
                        ctx.version.pk, "--operator", ctx.who("educator"),
                        "--decision", decision, "--rubric",
                        json.dumps(RUBRIC), "--notes", "g95a D-01",
                        "--confirm")
        finally:
            with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
                cursor.execute("RESET lock_timeout")
        assert state_fingerprint() == before
    finally:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock_all()")
        other.close()
