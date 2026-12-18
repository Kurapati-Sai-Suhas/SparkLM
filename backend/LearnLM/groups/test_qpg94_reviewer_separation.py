"""
QP-G94 Agent A (GR-153): three distinct people — technical reviewer !=
educational reviewer != approver — through the real commands, on the
legacy chain (with an EducationalReview) AND the canonical chain.

Every partition of the three identities (all distinct; T=E; T=A; E=A;
T=E=A) in both recording orders (technical first, educational first).
Only "all distinct" reaches an approval; every refusal writes nothing.
Then the re-check: rows inserted around the commands (as a race or an
edited client would) are refused at approval, promotion and publication.
"""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import authoring_evidence
from groups.models import (
    EducationalReview, Question, QuestionApproval, QuestionReview,
)
from groups import test_qpg90_canonical_lifecycle as _p5
from groups import test_qpg88_evidence_integrity as g88
from groups import test_qpg91_canonical_chain as chain

people = _p5.people
question = _p5.question
topic = g88.topic

RUBRIC = {key: True for key in EducationalReview.RUBRIC_KEYS}

#: (technical reviewer, educational reviewer, approver)
PARTITIONS = {
    "all-distinct": ("reviewer", "educator", "approver"),
    "T=E": ("reviewer", "reviewer", "approver"),
    "T=A": ("reviewer", "educator", "reviewer"),
    "E=A": ("reviewer", "educator", "educator"),
    "T=E=A": ("reviewer", "reviewer", "reviewer"),
}
ORDERS = ("technical-first", "educational-first")

def counts():
    return {"reviews": QuestionReview.objects.count(),
            "edu": EducationalReview.objects.count(),
            "approvals": QuestionApproval.objects.count(),
            "trust": list(Question.objects.order_by("pk").values_list(
                "trust_state", "status"))}


def attempt(fn):
    """(ok, message); a refusal must leave no state change."""
    before = counts()
    try:
        fn()
    except CommandError as exc:
        assert counts() == before, "a refusal left a state change"
        return False, str(exc)
    return True, ""


def educate(version, who, decision="accept", notes=""):
    args = ["--version", str(version.pk), "--operator", who.username,
            "--decision", decision, "--rubric", json.dumps(RUBRIC),
            "--confirm"]
    if notes:
        args += ["--notes", notes]
    call_command("educational_review_record", *args, stdout=StringIO())


def accepted_review_id(**filters):
    """The latest technical ACCEPT matching `filters`, or an id that does
    not exist (the approval then refuses: no recorded review)."""
    review = (QuestionReview.objects.filter(decision="ACCEPT", **filters)
              .order_by("-pk").first())
    return review.pk if review is not None else 999999


def check_matrix(record_technical, record_educational, approve, partition,
                 order, people, *, educational_accept_required):
    t, e, a = (people[name] for name in PARTITIONS[partition])
    steps = [("technical", lambda: record_technical(t)),
             ("educational", lambda: record_educational(e))]
    if order == "educational-first":
        steps.reverse()
    results = {name: attempt(fn) for name, fn in steps}
    first, second = steps[0][0], steps[1][0]
    assert results[first][0], results[first]
    if t == e:
        # Whichever of the two judgements comes second is refused.
        assert not results[second][0]
        assert "GR-153" in results[second][1], results[second]
        assert ("different person from the technical reviewer"
                if second == "educational" else
                "different person from the educational reviewer") in \
            results[second][1]
    else:
        assert results[second][0], results[second]
    technical_ok = results["technical"][0]
    educational_ok = results["educational"][0]

    ok, message = attempt(lambda: approve(a))
    if not technical_ok:
        assert not ok and "no recorded review" in message, message
    elif a == t:
        assert not ok and "recorded by the approving account" in message, \
            message
    elif educational_ok and a == e:
        assert not ok and "must be a different person from the " \
            "educational reviewer" in message, message
    elif educational_accept_required and not educational_ok:
        assert not ok and "no educational ACCEPT" in message, message
    else:
        assert ok, message
        approval = QuestionApproval.objects.latest("pk")
        people_involved = {approval.approved_by_id, approval.reviewed_by_id}
        if educational_ok:
            people_involved.add(e.pk)
        assert len(people_involved) == (3 if educational_ok else 2)
        assert partition == "all-distinct" or not educational_ok
    if not ok:
        assert not QuestionApproval.objects.exists()


# ═════════════════════════════════════════════════════════════
# Legacy chain (an EducationalReview of the legacy snapshot exists)
# ═════════════════════════════════════════════════════════════

def legacy_world(topic, people, monkeypatch, tmp_path, key):
    question, batch, _reference = g88.chain(topic, people["author"],
                                            monkeypatch, key)
    run = g88.gate(tmp_path, question, people["author"], "s", g88.SHOPPED)
    version = authoring_evidence.live_version(question, using="default")
    assert version is not None and run.question_version_id == version.pk
    return question, batch, run, version


@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("partition", sorted(PARTITIONS))
@pytest.mark.django_db
def test_legacy_chain_every_partition_and_order(
        topic, people, monkeypatch, tmp_path, partition, order):
    question, _batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, f"g94-sep-{partition}-{order}")
    check_matrix(
        lambda who: g88.record_review(question, run, who),
        lambda who: educate(version, who),
        lambda who: g88.approve(question, who, run, QuestionReview(
            pk=accepted_review_id(question=question))),
        partition, order, people, educational_accept_required=False)


# ═════════════════════════════════════════════════════════════
# Canonical chain (an educational ACCEPT is required, D4)
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("order", ORDERS)
@pytest.mark.parametrize("partition", sorted(PARTITIONS))
@pytest.mark.django_db
def test_canonical_chain_every_partition_and_order(
        question, people, tmp_path, partition, order):
    version, _reference, run = chain.evidence_ready(question, people,
                                                    tmp_path)
    digest, _ = chain.review_digest(version, people, run)

    def technical(who):
        call_command("question_review_record", "--version", str(version.pk),
                     "--quality-run", str(run.pk), "--digest", digest,
                     "--decision", "accept", "--operator", who.username,
                     "--confirm", stdout=StringIO())

    def approve(who):
        call_command("question_approve", "--version", str(version.pk),
                     "--quality-run", str(run.pk), "--review",
                     str(accepted_review_id(question_version=version)),
                     "--digest", digest, "--operator",
                     who.username, "--confirm", stdout=StringIO())

    check_matrix(technical, lambda who: educate(version, who), approve,
                 partition, order, people, educational_accept_required=True)


# ═════════════════════════════════════════════════════════════
# Objections are never refused on separation grounds
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_an_objection_by_the_other_reviewer_is_always_recorded(
        topic, people, monkeypatch, tmp_path):
    question, _batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, "g94-sep-objection")
    g88.record_review(question, run, people["reviewer"])
    # The technical reviewer objects educationally: recorded, and it blocks.
    educate(version, people["reviewer"], decision="reject",
            notes="the statement contradicts case 3")
    assert EducationalReview.objects.get().decision == "REJECT"
    # The educator objects technically: recorded too.
    g88.record_review(question, run, people["educator"], decision="reject",
                      findings="expected output of case 2 looks wrong")
    assert QuestionReview.objects.filter(decision="REJECT").count() == 1


@pytest.mark.django_db
def test_the_approver_may_not_record_a_technical_accept_afterwards(
        topic, people, monkeypatch, tmp_path):
    question, _batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, "g94-sep-after")
    review = g88.record_review(question, run, people["reviewer"])
    educate(version, people["educator"])
    g88.approve(question, people["approver"], run, review)
    ok, message = attempt(lambda: g88.record_review(question, run,
                                                    people["approver"]))
    assert not ok and "different person from the approver" in message


# ═════════════════════════════════════════════════════════════
# The re-check: rows that slipped past recording are refused later
# ═════════════════════════════════════════════════════════════

def _slipped_educational_review(version, who):
    """An educational ACCEPT written AROUND the command (a race or an
    edited client): the model allows it; the evidence checks must not."""
    return EducationalReview.objects.create(
        version=version, reviewer=who, decision="ACCEPT", rubric=RUBRIC)


@pytest.mark.django_db
def test_approval_refuses_a_technical_reviewer_who_also_reviewed_educationally(
        topic, people, monkeypatch, tmp_path):
    question, _batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, "g94-sep-slip-approve")
    review = g88.record_review(question, run, people["reviewer"])
    _slipped_educational_review(version, people["reviewer"])
    ok, message = attempt(lambda: g88.approve(question, people["approver"],
                                              run, review))
    assert not ok and "three different people (GR-153)" in message


@pytest.mark.django_db
def test_promotion_rechecks_the_three_people(topic, people, monkeypatch,
                                             tmp_path):
    question, batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, "g94-sep-slip-promote")
    review = g88.record_review(question, run, people["reviewer"])
    educate(version, people["educator"])
    g88.approve(question, people["approver"], run, review)
    g88.status(question, batch, people["author"],
               Question.STATUS_PENDING_REVIEW)
    _slipped_educational_review(version, people["reviewer"])
    approval = QuestionApproval.objects.get()
    problems = authoring_evidence.approval_version_problems(
        approval, question, using="default")
    assert any("GR-153" in p for p in problems), problems
    ok, message = attempt(lambda: g88.promote(question, people["approver"]))
    assert not ok and "three different people (GR-153)" in message
    assert g88.trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_publication_rechecks_the_three_people(topic, people, monkeypatch,
                                               tmp_path):
    question, batch, run, version = legacy_world(
        topic, people, monkeypatch, tmp_path, "g94-sep-slip-publish")
    review = g88.record_review(question, run, people["reviewer"])
    educate(version, people["educator"])
    g88.approve(question, people["approver"], run, review)
    g88.status(question, batch, people["author"],
               Question.STATUS_PENDING_REVIEW)
    g88.promote(question, people["approver"])
    assert g88.trust_of(question) == Question.TRUST_ORACLE_VERIFIED
    _slipped_educational_review(version, people["reviewer"])
    with pytest.raises(CommandError, match=r"three different people"):
        g88.status(question, batch, people["author"],
                   Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db
def test_identical_content_under_a_new_version_does_not_escape(
        question, people, tmp_path):
    """The educational side is matched by CONTENT (same digest), as the
    REJECT rule is (review D-02): a byte-identical later version carries
    the earlier educational review with it."""
    version, _reference, run = chain.evidence_ready(question, people,
                                                    tmp_path)
    educate(version, people["reviewer"])
    chain.record(question, people, tmp_path,
                 spec=_p5.spec_json(narrative="Reworded."), name="v2")
    v3 = chain.record(question, people, tmp_path, name="v3")
    assert v3.digest == version.digest and v3.pk != version.pk
    problems = authoring_evidence.technical_review_separation_problems(
        v3.pk, people["reviewer"].pk, using="default")
    assert problems and "GR-153" in problems[0]
    problems = authoring_evidence.educational_problems(
        v3.pk, using="default", technical_reviewer_id=people["reviewer"].pk)
    assert any("GR-153" in p for p in problems), problems


@pytest.mark.django_db
def test_a_technical_review_follows_identical_content_to_a_new_version(
        question, people, tmp_path):
    """The other direction of the same-content rule (mutation S7): a
    technical reviewer of v1 may not record the educational ACCEPT of a
    later version whose content is byte-identical to v1."""
    version, _reference, run = chain.evidence_ready(question, people,
                                                    tmp_path)
    digest, _ = chain.review_digest(version, people, run)
    chain.record_review(version, people, run, digest, who="reviewer")
    chain.record(question, people, tmp_path,
                 spec=_p5.spec_json(narrative="Reworded."), name="v2")
    v3 = chain.record(question, people, tmp_path, name="v3")
    assert v3.digest == version.digest and v3.pk != version.pk
    ok, message = attempt(lambda: educate(v3, people["reviewer"]))
    assert not ok and "GR-153" in message
    assert "technical review" in message and \
        "different person from the technical reviewer" in message
    # Another person may.
    educate(v3, people["educator"])
    assert EducationalReview.objects.filter(version=v3).count() == 1
