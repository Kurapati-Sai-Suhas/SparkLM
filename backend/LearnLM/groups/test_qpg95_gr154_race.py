"""
QP-G95 (Agent D, GR-154): CANONICAL promotion and publication racing an
educational REJECT, with two REAL PostgreSQL connections.

QP-G92's `test_qpg92_db_educational_races.py` covers the LEGACY chain; QP-G91's
m11/m12 tests show the canonical commands re-read under lock 47033 but with one
connection (the REJECT is recorded from inside the lock holder's own call).
Here every act runs through the real management command on its OWN
connection (one thread each, committed data, `transaction=True`):

  a  promotion holds 47033 -> the REJECT is SEEN waiting on that advisory
     lock in pg_locks; promotion commits; the REJECT lands after it and
     blocks publication (and canonical eligibility).
  b  the REJECT holds (inserted, uncommitted) -> promotion is SEEN waiting on
     47033 under its row lock, then refuses; nothing written.
  c1 publication holds 47033 -> the REJECT waits; publication commits; the
     REJECT lands after it, says it does NOT withdraw, and canonical
     eligibility is withdrawn (post-publication REJECT stays a manual
     withdrawal, owner decision / GR-137).
  c2 the REJECT holds -> publication waits on 47033, then refuses.
  d  a same-content SIBLING version (A -> B -> A) cannot be created under a
     held promotion: its foreign key waits on the question row lock, and
     since QP-G96 (GR-182) the re-check under that lock refuses it, so the
     sibling set promotion locked cannot grow at all (the sibling-REJECT
     case moved to test_qpg96_pipeline_versions, test d2).

Every wait is asserted from pg_locks (advisory lock classid 47033, objid =
the version id; or the COMMIT-time FK wait), never assumed. The Judge0
provider is FakeJudge0 (in-process, `requests` tripwire): a test double, not
Judge0, used only to build the configured-runtime chain. No network call.
"""

import json
import threading
import time
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from groups import authoring_evidence, pre_image
from groups import trust_derivation as td
from groups.models import (
    EducationalReview, Question, QuestionApproval, QuestionVersion,
    RemediationBatch,
)
from groups import test_qpg91_canonical_chain as _chain
from groups.test_qpg90_canonical_lifecycle import record, spec_json
from groups.test_qpg90_db_concurrency import (
    DEADLINE, Worker, hold_inside_transaction,
)

# Fixtures, re-exported by attribute so pytest finds them here (`no_network`
# is autouse: every `requests` entry point raises).
people = _chain.people
question = _chain.question
fake = _chain.fake
judge0_env = _chain.judge0_env
local = _chain.local
no_network = _chain.no_network

EDUCATIONAL_LOCK = authoring_evidence.EDUCATIONAL_LOCK_NAMESPACE
RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}

#: What each race observed, printed at the end (-s) for the report.
OBSERVED = {}


# ═════════════════════════════════════════════════════════════
# Lock observation (pg_locks), keyed on the exact advisory lock
# ═════════════════════════════════════════════════════════════

def advisory_locks():
    """(pid, classid, objid, objsubid, mode, granted) of every OTHER
    backend's advisory lock in this database."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT l.pid, l.classid::bigint, l.objid::bigint, l.objsubid, "
            "       l.mode, l.granted "
            "FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE l.locktype = 'advisory' "
            "  AND a.datname = current_database() "
            "  AND a.pid <> pg_backend_pid()")
        return cursor.fetchall()


def commit_waits():
    """(wait_event, first word of the statement, locktype, mode) of every
    OTHER backend waiting on a lock in this database."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.wait_event, upper(split_part(ltrim(a.query), ' ', 1)), "
            "       l.locktype, l.mode "
            "FROM pg_stat_activity a JOIN pg_locks l "
            "  ON l.pid = a.pid AND NOT l.granted "
            "WHERE a.datname = current_database() "
            "  AND a.wait_event_type = 'Lock' "
            "  AND a.pid <> pg_backend_pid()")
        return cursor.fetchall()


def educational_lock_rows(rows, version_id):
    """The rows of `rows` that ARE advisory lock (47033, version_id) in its
    two-int4 form (objsubid 2)."""
    return [row for row in rows
            if row[1] == EDUCATIONAL_LOCK and row[2] == int(version_id)
            and row[3] == 2]


def wait_until(worker, observe, matches):
    """Poll `observe()` until `matches(rows)` or `worker` finishes. The rows
    that matched, or None when the worker FINISHED first (no wait)."""
    deadline = time.monotonic() + DEADLINE
    while time.monotonic() < deadline:
        rows = observe()
        if matches(rows):
            return rows
        if not worker.is_alive():
            return None
        time.sleep(0.05)
    return None


def waits_on_educational_lock(version_id):
    """Matcher: one backend HOLDS (47033, version) and another WAITS on it."""
    def matches(rows):
        mine = educational_lock_rows(rows, version_id)
        held = {row[0] for row in mine if row[5]}
        waiting = {row[0] for row in mine if not row[5]}
        return bool(held) and bool(waiting) and not (held & waiting)
    return matches


def race(first, second, holding, release, key, observe, matches):
    """Start `first`, wait until it is paused inside its transaction, start
    `second`, OBSERVE `second` waiting, release, join both."""
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        OBSERVED["server_version"] = cursor.fetchone()[0]
    one = Worker(first)
    one.start()
    assert holding.wait(DEADLINE), f"{key}: the first act never paused"
    two = Worker(second)
    two.start()
    try:
        seen = wait_until(two, observe, matches)
        OBSERVED[key] = seen
        assert seen is not None, (
            f"{key}: the second connection finished while the first held "
            f"its locks (error: {two.error!r}); NOT serialized")
    finally:
        release.set()
        one.join(DEADLINE)
        two.join(DEADLINE)
    assert not one.is_alive() and not two.is_alive()
    return one, two


# ═════════════════════════════════════════════════════════════
# The acts, each through its real command
# ═════════════════════════════════════════════════════════════

def run_cmd(name, *args):
    out = StringIO()
    call_command(name, *[str(a) for a in args], stdout=out)
    return out.getvalue()


def objector(django_user_model, tag):
    """An educational reviewer who took no part in the chain (an objection
    is never refused on separation grounds, but a fresh account keeps the
    test about the lock, not about GR-153)."""
    return django_user_model.objects.create_user(
        username=f"g95-{tag}", email=f"g95-{tag}@example.test",
        password="pw", is_staff=True)


def reject(version, who, outputs=None):
    out = run_cmd("educational_review_record", "--version", version.pk,
                  "--operator", who.username, "--decision", "reject",
                  "--rubric", json.dumps(RUBRIC), "--notes",
                  "g95 race: the objective is not taught", "--confirm")
    if outputs is not None:
        outputs.append(out)
    return out


def promote(version, people):
    return run_cmd("question_promote", "--version", version.pk,
                   "--operator", people["approver"].username, "--confirm")


def publication_batch(question, people, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g95",
                                            created_by=people["author"])
    pre_image.capture(batch, question, people["author"])
    pre_image.freeze(batch, people["author"])
    question.refresh_from_db()
    return batch, pre_image.live_digest(question)


def publish(question, people, batch, digest):
    return run_cmd("question_status", "--batch", batch.batch_key,
                   "--question", question.pk, "--to", "PUBLISHED",
                   "--digest", digest, "--reason", "g95 race",
                   "--operator", people["approver"].username, "--local",
                   "--apply")


def hold_the_educational_lock(monkeypatch):
    """Pause the act right after it took 47033, inside its transaction."""
    return hold_inside_transaction(monkeypatch, authoring_evidence,
                                   "lock_version_for_educational_review")


def hold_a_reject_after_its_insert(monkeypatch):
    """Pause an EducationalReview INSERT after the row (and, through the
    0065 trigger, lock 47033) exists, before its transaction commits."""
    holding, release = threading.Event(), threading.Event()
    real = EducationalReview.save

    def save(self, *args, **kwargs):
        real(self, *args, **kwargs)
        if connection.in_atomic_block and not holding.is_set():
            holding.set()
            release.wait(DEADLINE)

    monkeypatch.setattr(EducationalReview, "save", save)
    return holding, release


def counts():
    return {"promoted": QuestionApproval.objects.filter(
                promoted_at__isnull=False).count(),
            "approvals": QuestionApproval.objects.count(),
            "rejects": EducationalReview.objects.filter(
                decision="REJECT").count(),
            "versions": QuestionVersion.objects.count(),
            "question": list(Question.objects.order_by("pk").values_list(
                "status", "trust_state", "verified_language"))}


def ready_to_promote(question, people, tmp_path):
    """Canonical version V approved on the CONFIGURED (fake Judge0) runtime,
    activated, the question PENDING_REVIEW: promotion would succeed."""
    _chain.pending(question)
    version, _run = _chain._approved_and_activated_on_fake(question, people,
                                                           tmp_path)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    return version


def ready_to_publish(question, people, tmp_path, key):
    version = ready_to_promote(question, people, tmp_path)
    promote(version, people)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    batch, digest = publication_batch(question, people, key)
    return version, batch, digest


def assert_not_eligible_for_the_reject(version):
    eligible, reasons = td.canonical_language_eligibility(
        version, "python", require_published=False)
    assert not eligible
    assert any("decided REJECT" in reason for reason in reasons), reasons


# ═════════════════════════════════════════════════════════════
# (a) / (b) canonical promotion vs REJECT
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_a_reject_during_canonical_promotion_waits_then_blocks_publication(
        question, people, tmp_path, fake, monkeypatch, django_user_model):
    version = ready_to_promote(question, people, tmp_path)
    educator = objector(django_user_model, "a")
    outputs = []
    holding, release = hold_the_educational_lock(monkeypatch)
    promoter, rejecter = race(
        lambda: promote(version, people),
        lambda: reject(version, educator, outputs),
        holding, release, "a promotion holds 47033",
        advisory_locks, waits_on_educational_lock(version.pk))
    assert promoter.error is None, promoter.error
    assert rejecter.error is None, rejecter.error
    # Serialized: the REJECT committed only after promotion did.
    assert rejecter.finished_at >= promoter.finished_at
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert EducationalReview.objects.filter(version=version,
                                            decision="REJECT").count() == 1
    # The REJECT tells the truth about what it does not undo.
    assert "does NOT withdraw" in outputs[0], outputs
    # ...and it blocks the NEXT stage: publication refuses, nothing written.
    # (The hold pauses only the FIRST locked call, so it is inert now; the
    # `requests` tripwire stays in place.)
    batch, digest = publication_batch(question, people, "g95-a")
    before = counts()
    with pytest.raises(CommandError, match="decided REJECT"):
        publish(question, people, batch, digest)
    assert counts() == before
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW
    assert_not_eligible_for_the_reject(version)


@pytest.mark.django_db(transaction=True)
def test_b_canonical_promotion_during_a_reject_waits_then_is_refused(
        question, people, tmp_path, fake, monkeypatch, django_user_model):
    version = ready_to_promote(question, people, tmp_path)
    educator = objector(django_user_model, "b")
    before = counts()
    holding, release = hold_a_reject_after_its_insert(monkeypatch)
    rejecter, promoter = race(
        lambda: reject(version, educator),
        lambda: promote(version, people),
        holding, release, "b REJECT holds 47033",
        advisory_locks, waits_on_educational_lock(version.pk))
    assert rejecter.error is None, rejecter.error
    assert isinstance(promoter.error, CommandError), promoter.error
    assert "decided REJECT" in str(promoter.error)
    assert "Nothing written" in str(promoter.error)
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_UNVERIFIED
    after = counts()
    assert after["rejects"] == before["rejects"] + 1
    after["rejects"] = before["rejects"]
    assert after == before, "the refused promotion left a state change"


# ═════════════════════════════════════════════════════════════
# (c) canonical publication vs REJECT
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db(transaction=True)
def test_c1_a_reject_during_canonical_publication_waits_then_withdraws_eligibility(
        question, people, tmp_path, fake, monkeypatch, django_user_model):
    version, batch, digest = ready_to_publish(question, people, tmp_path,
                                              "g95-c1")
    educator = objector(django_user_model, "c1")
    outputs = []
    holding, release = hold_the_educational_lock(monkeypatch)
    publisher, rejecter = race(
        lambda: publish(question, people, batch, digest),
        lambda: reject(version, educator, outputs),
        holding, release, "c1 publication holds 47033",
        advisory_locks, waits_on_educational_lock(version.pk))
    assert publisher.error is None, publisher.error
    assert rejecter.error is None, rejecter.error
    assert rejecter.finished_at >= publisher.finished_at
    question.refresh_from_db()
    assert question.status == Question.STATUS_PUBLISHED
    # Post-publication REJECT: a manual withdrawal (owner decision); the
    # command says so, and canonical eligibility is withdrawn at once.
    assert "already PUBLISHED" in outputs[0], outputs
    assert "does NOT withdraw" in outputs[0], outputs
    eligible, reasons = td.canonical_language_eligibility(version, "python")
    assert not eligible
    assert any("decided REJECT" in reason for reason in reasons), reasons
    # GR-137 (owner decision, accepted): the LEGACY predicate
    # (PUBLISHED and ORACLE_VERIFIED) is NOT withdrawn by a post-publication
    # REJECT; only a deliberate question_demote / question_status does that.
    # Pinned so a change to this residual is a visible decision.
    assert question.is_adaptive_eligible


@pytest.mark.django_db(transaction=True)
def test_c2_canonical_publication_during_a_reject_waits_then_is_refused(
        question, people, tmp_path, fake, monkeypatch, django_user_model):
    version, batch, digest = ready_to_publish(question, people, tmp_path,
                                              "g95-c2")
    educator = objector(django_user_model, "c2")
    before = counts()
    holding, release = hold_a_reject_after_its_insert(monkeypatch)
    rejecter, publisher = race(
        lambda: reject(version, educator),
        lambda: publish(question, people, batch, digest),
        holding, release, "c2 REJECT holds 47033",
        advisory_locks, waits_on_educational_lock(version.pk))
    assert rejecter.error is None, rejecter.error
    assert publisher.error is not None, "publication went through"
    assert "decided REJECT" in str(publisher.error), publisher.error
    assert "Nothing written" in str(publisher.error)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW
    after = counts()
    assert after["rejects"] == before["rejects"] + 1
    after["rejects"] = before["rejects"]
    assert after == before, "the refused publication left a state change"
    assert_not_eligible_for_the_reject(version)


# ═════════════════════════════════════════════════════════════
# (d) a same-content sibling cannot appear behind a held promotion
# ═════════════════════════════════════════════════════════════

def at_commit_fk_wait(rows):
    """The sibling's transaction waits on the question row where its
    foreign key fires (Django FKs are DEFERRABLE INITIALLY DEFERRED: the FOR
    KEY SHARE on the question row conflicts with the act's FOR UPDATE).
    Since QP-G96 (GR-182) `record_canonical` fires it at its under-lock
    re-check (`SET CONSTRAINTS ALL IMMEDIATE`) instead of at COMMIT."""
    return any(row in (("transactionid", "COMMIT", "transactionid",
                        "ShareLock"),
                       ("transactionid", "SET", "transactionid",
                        "ShareLock")) for row in rows)


@pytest.mark.django_db(transaction=True)
def test_d_a_same_content_sibling_waits_for_promotion_then_its_reject_blocks(
        question, people, tmp_path, fake, monkeypatch, django_user_model):
    version = ready_to_promote(question, people, tmp_path)
    # A -> B: version B is recorded while A stays the ACTIVATED version.
    other = record(question, people, tmp_path, name="g95-b",
                   spec=spec_json(narrative="Count the matching entries."))
    assert other.pk != version.pk and other.digest != version.digest
    assert authoring_evidence.current_canonical_version(question).pk == \
        version.pk
    assert authoring_evidence.same_content_version_ids(
        version.pk, using="default") == [version.pk]
    educator = objector(django_user_model, "d")
    holding, release = hold_the_educational_lock(monkeypatch)
    # B -> A: byte-identical content to the version being promoted.
    promoter, sibling_writer = race(
        lambda: promote(version, people),
        lambda: record(question, people, tmp_path, name="g95-a-again"),
        holding, release, "d promotion holds the question row",
        commit_waits, at_commit_fk_wait)
    assert promoter.error is None, promoter.error
    assert sibling_writer.finished_at >= promoter.finished_at
    question.refresh_from_db()
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    # QP-G96 (GR-182, closing Agent D finding D-03): QP-G95 recorded this
    # sibling on a question that had become ORACLE_VERIFIED, because the
    # trust refusal was an UNLOCKED pre-check. `record_canonical` now
    # re-checks under the question lock after the wait observed above, so
    # the sibling is refused and nothing is written: the sibling set
    # promotion locked cannot grow at all.
    assert isinstance(sibling_writer.error, CommandError), \
        sibling_writer.error
    assert "re-checked under the question lock" in str(sibling_writer.error)
    assert QuestionVersion.objects.filter(question=question).latest(
        "number").pk == other.pk
    # The REJECT-of-a-sibling half (review D-02) needs a sibling recorded
    # BEFORE promotion now: test_qpg96_pipeline_versions::
    # test_gr154_d2_a_sibling_recorded_before_promotion_is_still_judged.
    # The promoted version's own REJECT still blocks publication.
    reject(version, educator)
    batch, digest = publication_batch(question, people, "g95-d")
    before = counts()
    with pytest.raises(CommandError, match="decided REJECT"):
        publish(question, people, batch, digest)
    assert counts() == before
    assert_not_eligible_for_the_reject(version)


# ═════════════════════════════════════════════════════════════
# GR-158 (audit task 2): how many metadata GETs each command makes, measured
# on FakeJudge0 (no network), and whether the limits check can pass vacuously
# ═════════════════════════════════════════════════════════════

def metadata_paths(fake, start=0):
    base = len(fake.base)
    return [call["url"][base:] for call in fake.calls[start:]
            if call["method"] == "GET" and call["kind"] == "metadata"]


def runtime_identity_check(fake, monkeypatch):
    """`runtime_identity --check`, which builds its provider on `requests`."""
    import requests

    monkeypatch.setattr(requests, "get", fake.get)
    return run_cmd("runtime_identity", "--check")


@pytest.mark.django_db
def test_gr158_metadata_gets_per_command(question, people, tmp_path, fake,
                                         monkeypatch):
    # runtime_identity --check: /about + /config_info + 5 x /languages/{id}.
    runtime_identity_check(fake, monkeypatch)
    paths = metadata_paths(fake)
    assert len(paths) == 7, paths
    assert paths[:2] == ["/about", "/config_info"]
    assert sorted(paths[2:]) == sorted(f"/languages/{lang.judge0_id}"
                                       for lang in _chain_languages())
    assert fake.posts == 0 and fake.polls == 0

    # certify_language (one language per run): 3.
    _chain.pending(question)
    version = record(question, people, tmp_path)
    _chain.add_reference(question, people, "python")
    start = len(fake.calls)
    run_cmd("certify_language", "--version", version.pk, "--language",
            "python", "--operator", people["author"].username, "--runner",
            "judge0", "--max-submissions", _chain.JUDGE0_CERT_BUDGET,
            "--record")
    assert metadata_paths(fake, start) == ["/about", "/config_info",
                                           f"/languages/{python_id()}"]

    # oracle_execute and quality_gate re-observe (GR-147): 3 each.
    for name, args in (
            ("oracle_execute", ["--execute", "--max-submissions",
                                2 * len(_chain.CASES)]),
            ("quality_gate", ["--spec", _chain.mutant_file(
                tmp_path, question, "python"), "--record", "--confirm",
                "--max-submissions", _chain.GATE_BUDGET])):
        start = len(fake.calls)
        run_cmd(name, "--version", version.pk, "--runner", "judge0",
                "--operator", people["author"].username, *args)
        assert metadata_paths(fake, start) == [
            "/about", "/config_info", f"/languages/{python_id()}"], name


def _chain_languages():
    from common import languages
    return languages.REGISTRY


def python_id():
    from common import languages
    return languages.get("python").judge0_id


# Agent D finding D-02 (GR-158), fixed by the lead: `runtime_identity --check`
# used to pass when /config_info omitted max_cpu_time_limit / max_memory_limit.
@pytest.mark.django_db
def test_gr158_the_limits_check_fails_closed_without_provider_maxima(
        fake, monkeypatch):
    fake.config_info.pop("max_cpu_time_limit", None)
    fake.config_info.pop("max_memory_limit", None)
    try:
        runtime_identity_check(fake, monkeypatch)
    except CommandError:
        return
    raise AssertionError("runtime_identity --check exited 0 although the "
                         "provider reported no maxima for the limits sent")


def test_zz_print_observed():
    print("\nQP-G95 GR-154 canonical race observations:")
    for key in sorted(OBSERVED):
        print(f"  {key}: {OBSERVED[key]}")
