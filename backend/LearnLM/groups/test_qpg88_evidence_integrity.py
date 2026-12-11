"""
QP-G88 — regression tests for the independent review of QP-G87.

Each test is a reviewer probe turned around. At 0bed227 the probe PASSED,
i.e. the defect was reproducible (saved: scratchpad g88/review/probes/
*.output.txt). Here the same scenario must be REFUSED, through the same real
commands, and the legitimate route next to it must still work.

    F-01  a cherry-picked mutation campaign was approved (GR-102)
    F-02  a recorded REJECT of the exact artifact blocked nothing (GR-104)
    F-03  the direct writers applied an artifact with no manifest (GR-103)

F-04 (every suite writer calls the authoring guard) is tested in each
writer's own module, next to its fixtures.

Local test database only. Judge0 is replaced by an in-process stand-in that
never opens a socket; no LLM provider is constructed.
"""

import json
import pathlib
import re
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from groups import authoring_evidence, coding_views, pre_image
from groups.conftest import (
    bypassing_append_only, gate_report, recorded_quality_run, staff_account,
    write_slice,
)
from groups.management.commands import _question_trust as trust
from groups.models import (
    CodingPortal, QualityRun, Question, QuestionApproval, QuestionReview,
    ReferenceSolution, RemediationAction, RemediationBatch, Topic,
)

REFERENCE = ("class Solution:  # REFERENCE-G88\n"
             "    def solve(self, n: int) -> int:\n"
             "        return n * 2\n")
#: Wrong for every input: killed by any case.
TRIVIAL = ("class Solution:  # TRIVIAL-G88\n"
           "    def solve(self, n: int) -> int:\n"
           "        return n\n")
#: Another wrong solution: killed by any case.
OFF_BY_ONE = ("class Solution:  # OFF-BY-ONE-G88\n"
              "    def solve(self, n: int) -> int:\n"
              "        return n * 2 + 1\n")
#: Wrong only for n >= 100; the suite holds 1..12, so it SURVIVES.
SURVIVOR = ("class Solution:  # SURVIVOR-G88\n"
            "    def solve(self, n: int) -> int:\n"
            "        return n * 2 if n < 100 else 0\n")


@pytest.fixture
def topic(db):
    portal = CodingPortal.objects.create(name="G88 Evidence Portal")
    row, _ = Topic.objects.get_or_create(
        name="G88EvidenceTopic", defaults={"structure_type": "flat",
                                           "portal": portal})
    return row


@pytest.fixture
def staff(django_user_model):
    return django_user_model.objects.create_user(
        username="g88-approver", password="pw", is_staff=True)


def judge0(monkeypatch):
    """Doubles n for the reference and the survivor; anything else is wrong."""
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")

    def stand_in(source, language, stdin=""):
        if "REFERENCE-G88" in source or "SURVIVOR-G88" in source:
            stdout = str(int(re.findall(r"-?\d+", stdin)[0]) * 2)
        else:
            stdout = "WRONG"
        return {"status_id": 3, "status": "Accepted", "stdout": stdout,
                "stderr": "", "compile_output": ""}

    monkeypatch.setattr(coding_views, "_run_on_judge0", stand_in)


def chain(topic, staff, monkeypatch, key):
    """Question + frozen batch + reviewed reference + Oracle evidence, all
    through the real commands."""
    judge0(monkeypatch)
    question = Question.objects.create(
        title="Double it", content="<p>Return twice n.</p>", topic=topic,
        base_difficulty=1200.0,
        boilerplate_code={"python": "class Solution:\n"
                                    "    def solve(self, n: int) -> int:\n"
                                    "        pass\n"},
        hidden_test_cases=[{"stdin": f"{n}\n", "expected_output": str(n * 2),
                            "category": "typical"} for n in range(1, 13)],
        hidden_wrapper_code={}, execution_contract_version="v1",
        status=Question.STATUS_DRAFT)
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g88",
                                            created_by=staff)
    pre_image.capture(batch, question, staff)
    pre_image.freeze(batch, staff)
    reference = ReferenceSolution.objects.create(
        question=question, language="python", source_code=REFERENCE,
        origin=ReferenceSolution.ORIGIN_HUMAN)
    for action, extra in (("submit", []), ("approve", ["--confirm"]),
                          ("activate", [])):
        call_command("reference_review", action, str(reference.pk),
                     "--operator", staff.username, *extra, stdout=StringIO())
    reference.refresh_from_db()
    call_command("oracle_execute", "--question", str(question.pk),
                 "--execute", "--operator", staff.username, stdout=StringIO())
    question.refresh_from_db()
    # GR-115 (QP-G90): evidence binds a recorded version of the content.
    from groups import question_versions
    question_versions.snapshot_legacy(question, label="test-g88-chain")
    return question, batch, reference


def mutant(identifier, tier, source, **extra):
    return dict({"identifier": identifier, "tier": tier,
                 "description": identifier, "source": source}, **extra)


#: Two easy mutants: a PASS.
SHOPPED = [mutant("t1-trivial", 1, TRIVIAL), mutant("t2-trivial", 2, TRIVIAL)]
#: The same two plus a hard Tier-1 mutant that survives: a FAIL.
FULL = SHOPPED + [mutant("t1-overflow", 1, SURVIVOR)]
#: The same two plus another killed mutant: a STRONGER pass.
STRONGER = SHOPPED + [mutant("t1-off-by-one", 1, OFF_BY_ONE)]


def gate(tmp_path, question, staff, name, mutants):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({
        "question": question.pk, "input_contract": {"description": "n"},
        "mutants": mutants}), encoding="utf-8")
    out = StringIO()
    call_command("quality_gate", "--question", str(question.pk),
                 "--operator", staff.username, "--spec", str(path),
                 "--record", stdout=out)
    return QualityRun.objects.filter(question=question).latest("pk")


def digest_for(question, reference, run):
    return trust.build(question, reference,
                       authoring_evidence.outcome_of(run)).digest()


def record_review(question, run, who, decision="accept", findings=""):
    args = ["--question", str(question.pk), "--operator", who.username,
            "--quality-run", str(run.pk),
            "--digest", digest_for(question, question.reference_solutions
                                   .get(is_active=True), run),
            "--decision", decision, "--confirm"]
    if findings:
        args += ["--findings", findings]
    call_command("question_review_record", *args, stdout=StringIO())
    return QuestionReview.objects.filter(question=question).latest("pk")


def approve(question, staff, run, review, *extra):
    reference = question.reference_solutions.get(is_active=True)
    out = StringIO()
    call_command("question_approve", "--question", str(question.pk),
                 "--operator", staff.username, "--quality-run", str(run.pk),
                 "--review", str(review.pk),
                 "--digest", digest_for(question, reference, run),
                 *(extra or ("--confirm",)), stdout=out)
    return out.getvalue()


def status(question, batch, staff, target):
    question.refresh_from_db()
    call_command("question_status", "--batch", batch.batch_key,
                 "--question", str(question.pk), "--to", target,
                 "--digest", pre_image.live_digest(question),
                 "--reason", "g88", "--operator", staff.username, "--local",
                 "--apply", stdout=StringIO())


def promote(question, staff):
    call_command("question_promote", "--question", str(question.pk),
                 "--operator", staff.username, "--confirm", stdout=StringIO())


def review_output(question, staff, run):
    out = StringIO()
    call_command("question_review", "--question", str(question.pk),
                 "--operator", staff.username, "--quality-run", str(run.pk),
                 stdout=out)
    return out.getvalue()


def trust_of(question):
    question.refresh_from_db()
    return question.trust_state


# ═════════════════════════════════════════════════════════════
# F-01 — the cited run must be the whole campaign measured on this state
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_f01_a_run_that_drops_a_measured_mutant_is_not_approved(
        tmp_path, topic, staff, monkeypatch):
    """Probe P01 turned around. The review was recorded while the shopped
    run was the only one; a fuller run on the SAME state then failed. The
    approval citing the shopped run is refused."""
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g88-f01")
    shopped = gate(tmp_path, question, staff, "shopped", SHOPPED)
    review = record_review(question, shopped, staff_account("g88-reviewer"))
    full = gate(tmp_path, question, staff, "full", FULL)
    assert (shopped.verdict, full.verdict) == ("PASS", "FAIL")
    assert shopped.binding_digest == full.binding_digest

    with pytest.raises(CommandError, match="may not drop a measured mutant"):
        approve(question, staff, shopped, review)
    assert not QuestionApproval.objects.filter(question=question).exists()


@pytest.mark.django_db
def test_f01_a_review_of_a_run_that_drops_a_mutant_is_not_recorded(
        tmp_path, topic, staff, monkeypatch):
    question, _batch, _reference = chain(topic, staff, monkeypatch,
                                         "g88-f01-review")
    shopped = gate(tmp_path, question, staff, "shopped", SHOPPED)
    gate(tmp_path, question, staff, "full", FULL)
    with pytest.raises(CommandError, match="may not drop a measured mutant"):
        record_review(question, shopped, staff_account("g88-reviewer"))
    assert not QuestionReview.objects.filter(question=question).exists()


@pytest.mark.django_db
def test_f01_a_run_recorded_after_approval_blocks_promotion(
        tmp_path, topic, staff, monkeypatch):
    """The re-check at promotion sees evidence recorded AFTER approval."""
    question, batch, _reference = chain(topic, staff, monkeypatch,
                                        "g88-f01-late")
    shopped = gate(tmp_path, question, staff, "shopped", SHOPPED)
    approve(question, staff, shopped,
            record_review(question, shopped, staff_account("g88-reviewer")))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)

    gate(tmp_path, question, staff, "full", FULL)
    with pytest.raises(CommandError, match="may not drop a measured mutant"):
        promote(question, staff)
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_f01_a_stronger_campaign_is_approved_and_the_weaker_is_not(
        tmp_path, topic, staff, monkeypatch):
    """Adding mutants is welcome; only DROPPING one is refused."""
    question, batch, _reference = chain(topic, staff, monkeypatch,
                                        "g88-f01-strong")
    shopped = gate(tmp_path, question, staff, "shopped", SHOPPED)
    stronger = gate(tmp_path, question, staff, "stronger", STRONGER)
    assert stronger.verdict == "PASS"
    reviewer = staff_account("g88-reviewer")

    with pytest.raises(CommandError, match="may not drop a measured mutant"):
        record_review(question, shopped, reviewer)
    approve(question, staff, stronger, record_review(question, stronger,
                                                     reviewer))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)
    assert trust_of(question) == Question.TRUST_ORACLE_VERIFIED


@pytest.mark.django_db
def test_f01_the_same_mutant_with_two_outcomes_is_refused(
        topic, staff, monkeypatch):
    """Same name, same source, same state, different outcome: either the
    measurement is nondeterministic or a record was manipulated."""
    question, _batch, reference = chain(topic, staff, monkeypatch,
                                        "g88-f01-disagree")
    killed = recorded_quality_run(question, reference, recorded_by=staff,
                                  report=gate_report(outcome="KILLED"))
    survived = recorded_quality_run(question, reference, recorded_by=staff,
                                    report=gate_report(outcome="SURVIVED"))
    problems = authoring_evidence.campaign_problems(killed, using="default")
    assert any("disagrees with itself" in p for p in problems), problems
    assert any(f"quality run {survived.pk}" in p for p in problems)


@pytest.mark.django_db
def test_f01_a_renamed_source_is_a_different_mutant(topic, staff,
                                                    monkeypatch):
    """A mutant is its SOURCE, not its name: reusing "t1-a" for different
    code does not make the earlier measurement go away."""
    question, _batch, reference = chain(topic, staff, monkeypatch,
                                        "g88-f01-source")
    first = recorded_quality_run(
        question, reference, recorded_by=staff,
        mutant_sources={"t1-a": ("python", "# the hard one\n"),
                        "t2-b": ("python", "# b\n")})
    recorded_quality_run(
        question, reference, recorded_by=staff,
        mutant_sources={"t1-a": ("python", "# an easy one\n"),
                        "t2-b": ("python", "# b\n")})
    problems = authoring_evidence.campaign_problems(first, using="default")
    assert any("'t1-a'" in p and "may not drop" in p for p in problems)


@pytest.mark.django_db
def test_f01_a_row_with_no_source_digest_is_not_evidence(topic, staff,
                                                         monkeypatch):
    question, _batch, reference = chain(topic, staff, monkeypatch,
                                        "g88-f01-nodigest")
    run = recorded_quality_run(question, reference, recorded_by=staff)
    rows = [dict(row) for row in run.mutant_results]
    del rows[0]["source_sha256"]
    with bypassing_append_only():           # the database refuses it (0056)
        QualityRun.objects.filter(pk=run.pk).update(mutant_results=rows)
    run.refresh_from_db()
    problems = authoring_evidence.quality_run_problems(run, question,
                                                       reference)
    assert any("records no source digest" in p for p in problems)


@pytest.mark.django_db
def test_f01_the_review_shows_every_mutant_and_each_exclusion_reason(
        tmp_path, topic, staff, monkeypatch):
    """A reviewer accepts the mutants, not two rates: every row is shown,
    and an exclusion carries its written argument."""
    question, _batch, _reference = chain(topic, staff, monkeypatch,
                                         "g88-f01-show")
    argument = "differs only for n >= 100, outside the stated range"
    run = gate(tmp_path, question, staff, "shown", SHOPPED + [
        mutant("t2-equivalent", 2, SURVIVOR, equivalence_argument=argument)])
    text = review_output(question, staff, run)
    for identifier in ("t1-trivial", "t2-trivial", "t2-equivalent"):
        assert identifier in text
    assert "EQUIVALENT" in text and argument in text
    row = next(r for r in run.mutant_results
               if r["identifier"] == "t2-equivalent")
    assert row["detail"] == argument
    assert re.fullmatch(r"[0-9a-f]{64}", row["source_sha256"])


# ═════════════════════════════════════════════════════════════
# F-02 — a recorded REJECT of the exact artifact blocks it
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_f02_a_rejection_blocks_approval_of_that_artifact(
        tmp_path, topic, staff, monkeypatch):
    """Probe P02 turned around: another reviewer's ACCEPT no longer
    outvotes a rejection, and the dry run says so."""
    question, _batch, _reference = chain(topic, staff, monkeypatch, "g88-f02")
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    record_review(question, run, staff_account("g88-rejecter"), "reject",
                  "case 7 is wrong: the answer key is off by one")
    acceptance = record_review(question, run, staff_account("g88-acceptor"))

    # The dry run reports rather than raises; at 0bed227 its plan did not
    # mention the rejection at all (probe P02: "mentions REJECT: False").
    plan = approve(question, staff, run, acceptance, "--dry-run")
    assert "REJECTED this exact artifact" in plan
    assert "case 7 is wrong" in plan
    with pytest.raises(CommandError, match="REJECTED this exact artifact"):
        approve(question, staff, run, acceptance)
    assert not QuestionApproval.objects.filter(question=question).exists()
    assert "case 7 is wrong" in review_output(question, staff, run)


@pytest.mark.django_db
def test_f02_a_rejection_after_approval_blocks_promotion(
        tmp_path, topic, staff, monkeypatch):
    question, batch, _reference = chain(topic, staff, monkeypatch,
                                        "g88-f02-late")
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    approve(question, staff, run,
            record_review(question, run, staff_account("g88-acceptor")))
    record_review(question, run, staff_account("g88-rejecter"), "reject",
                  "still wrong after approval")
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    with pytest.raises(CommandError, match="REJECTED this exact artifact"):
        promote(question, staff)
    assert trust_of(question) == Question.TRUST_UNVERIFIED


@pytest.mark.django_db
def test_f02_a_rejection_after_promotion_blocks_publication(
        tmp_path, topic, staff, monkeypatch):
    question, batch, _reference = chain(topic, staff, monkeypatch,
                                        "g88-f02-publish")
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    approve(question, staff, run,
            record_review(question, run, staff_account("g88-acceptor")))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)
    record_review(question, run, staff_account("g88-rejecter"), "reject",
                  "found after promotion")
    with pytest.raises(CommandError, match="REJECTED this exact artifact"):
        status(question, batch, staff, Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW


@pytest.mark.django_db
def test_f02_changing_the_artifact_is_how_a_rejection_is_resolved(
        tmp_path, topic, staff, monkeypatch):
    """The rejection names ONE digest. A changed artifact (here a stronger
    campaign, so a different quality outcome) is a different digest, and
    an ACCEPT of it may be approved."""
    question, _batch, reference = chain(topic, staff, monkeypatch,
                                        "g88-f02-resolve")
    weak = gate(tmp_path, question, staff, "weak", SHOPPED)
    record_review(question, weak, staff_account("g88-rejecter"), "reject",
                  "the campaign has no off-by-one mutant")
    stronger = gate(tmp_path, question, staff, "stronger", STRONGER)
    assert digest_for(question, reference, stronger) != \
        digest_for(question, reference, weak)
    approve(question, staff, stronger,
            record_review(question, stronger, staff_account("g88-acceptor")))
    assert QuestionApproval.objects.filter(question=question).exists()


# ═════════════════════════════════════════════════════════════
# F-03 — the direct writers apply only a manifest-bound artifact
# ═════════════════════════════════════════════════════════════

VARIADIC = ("class Solution:\n    def solve(self, *args, **kwargs):\n"
            "        pass")
DECLARED = ("class Solution:\n    def solve(self, x: int) -> int:\n"
            "        pass\n")
STATEMENT = "<p>Return x.</p>"


def placeholder(topic, pk):
    return Question.objects.create(
        id=pk, title="Placeholder", topic=topic, base_difficulty=1200.0,
        content=f"<p>{Question.PLACEHOLDER_MARKER} Placeholder</p>",
        boilerplate_code={"python": VARIADIC}, hidden_test_cases=[],
        hidden_wrapper_code={}, execution_contract_version="v1",
        status=Question.STATUS_DRAFT)


def frozen(question, staff, key):
    batch = RemediationBatch.objects.create(batch_key=key, purpose="g88",
                                            created_by=staff)
    pre_image.capture(batch, question, staff)
    pre_image.freeze(batch, staff)
    return batch


def write(command, question, batch, staff, file_option, path, *manifest):
    question.refresh_from_db()
    call_command(command, file_option, str(path), *manifest,
                 "--expect-digest", pre_image.live_digest(question),
                 "--batch", batch.batch_key, "--question", str(question.pk),
                 "--reason", "g88", "--operator", staff.username, "--local",
                 "--apply", stdout=StringIO())


def untouched(question, before):
    question.refresh_from_db()
    assert pre_image.question_state(question) == before
    assert not RemediationAction.objects.filter(question=question).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("command,option", [
    ("reseed_statement", "--content-file"),
    ("declare_signature", "--source-file")])
def test_f03_a_direct_writer_requires_a_manifest(tmp_path, topic, staff,
                                                 command, option):
    """Probe P07 turned around: no manifest, no write."""
    question = placeholder(topic, 9881)
    batch = frozen(question, staff, "g88-f03-none")
    before = pre_image.question_state(question)
    path = tmp_path / "anything.txt"
    path.write_text(STATEMENT if option == "--content-file" else DECLARED,
                    encoding="utf-8")
    with pytest.raises(CommandError, match="--manifest"):
        write(command, question, batch, staff, option, path)
    with pytest.raises(CommandError, match="no generation manifest"):
        write(command, question, batch, staff, option, path,
              "--manifest", str(tmp_path / "missing.manifest.json"))
    untouched(question, before)


@pytest.mark.django_db
def test_f03_a_manifest_for_another_question_is_refused(tmp_path, topic,
                                                        staff):
    question, other = placeholder(topic, 9882), placeholder(topic, 9883)
    batch = RemediationBatch.objects.create(batch_key="g88-f03-other",
                                            purpose="g88", created_by=staff)
    for row in (question, other):
        pre_image.capture(batch, row, staff)
    pre_image.freeze(batch, staff)
    before = pre_image.question_state(question)
    directory = pathlib.Path(write_slice(tmp_path / "other", other,
                                         STATEMENT, DECLARED, batch=batch))
    with pytest.raises(CommandError, match=f"the manifest is for question "
                                           f"{other.pk}"):
        write("reseed_statement", question, batch, staff, "--content-file",
              directory / f"{other.pk}.statement.html",
              "--manifest", str(directory / f"{other.pk}.manifest.json"))
    untouched(question, before)


@pytest.mark.django_db
def test_f03_a_manifest_for_another_batch_is_refused(tmp_path, topic, staff):
    question = placeholder(topic, 9884)
    earlier = frozen(question, staff, "g88-f03-earlier")
    later = frozen(question, staff, "g88-f03-later")
    before = pre_image.question_state(question)
    directory = pathlib.Path(write_slice(tmp_path / "s", question, STATEMENT,
                                         DECLARED, batch=later))
    with pytest.raises(CommandError, match="was generated for batch"):
        write("reseed_statement", question, earlier, staff, "--content-file",
              directory / f"{question.pk}.statement.html",
              "--manifest", str(directory / f"{question.pk}.manifest.json"))
    untouched(question, before)


@pytest.mark.django_db
def test_f03_a_starter_generated_for_another_statement_is_refused(
        tmp_path, topic, staff):
    """The statement landed from manifest A; a starter from manifest B —
    valid in itself, generated alongside a DIFFERENT statement — is not
    declared on it."""
    question = placeholder(topic, 9885)
    batch = frozen(question, staff, "g88-f03-pair")
    first = pathlib.Path(write_slice(tmp_path / "a", question, STATEMENT,
                                     DECLARED, batch=batch))
    write("reseed_statement", question, batch, staff, "--content-file",
          first / f"{question.pk}.statement.html",
          "--manifest", str(first / f"{question.pk}.manifest.json"))
    second = pathlib.Path(write_slice(tmp_path / "b", question,
                                      "<p>Another statement.</p>", DECLARED,
                                      batch=batch))
    with pytest.raises(CommandError, match="belongs to another statement"):
        write("declare_signature", question, batch, staff, "--source-file",
              second / f"{question.pk}.starter.py",
              "--manifest", str(second / f"{question.pk}.manifest.json"))
    question.refresh_from_db()
    assert question.content == STATEMENT
    assert question.boilerplate_code["python"] == VARIADIC


@pytest.mark.django_db
def test_f03_the_bound_direct_route_still_works(tmp_path, topic, staff):
    """The legitimate route: one manifest, both writers, run directly."""
    question = placeholder(topic, 9886)
    batch = frozen(question, staff, "g88-f03-bound")
    directory = pathlib.Path(write_slice(tmp_path / "s", question, STATEMENT,
                                         DECLARED, batch=batch))
    manifest = ("--manifest", str(directory / f"{question.pk}.manifest.json"))
    write("reseed_statement", question, batch, staff, "--content-file",
          directory / f"{question.pk}.statement.html", *manifest)
    write("declare_signature", question, batch, staff, "--source-file",
          directory / f"{question.pk}.starter.py", *manifest)
    question.refresh_from_db()
    assert question.content == STATEMENT
    assert question.boilerplate_code["python"] == DECLARED


# ═════════════════════════════════════════════════════════════
# F-17 — publication re-derives the chain UNDER the lock
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_f17_a_rejection_recorded_between_plan_and_lock_stops_publication(
        tmp_path, topic, staff, monkeypatch):
    """The plan is checked, then a reviewer records a REJECT, then the lock
    is taken. Before QP-G88 only status and trust were re-checked under the
    lock, so the question was published on evidence already withdrawn."""
    from groups.management.commands import question_status as status_cmd

    question, batch, _reference = chain(topic, staff, monkeypatch,
                                        "g88-f17")
    run = gate(tmp_path, question, staff, "s", SHOPPED)
    approve(question, staff, run,
            record_review(question, run, staff_account("g88-acceptor")))
    status(question, batch, staff, Question.STATUS_PENDING_REVIEW)
    promote(question, staff)

    real = status_cmd.Command._render_plan

    def render_then_reject(self, *args, **kwargs):
        real(self, *args, **kwargs)
        record_review(question, run, staff_account("g88-late-rejecter"),
                      "reject", "case 9 is wrong")

    monkeypatch.setattr(status_cmd.Command, "_render_plan",
                        render_then_reject)
    with pytest.raises(CommandError, match="between the plan and the lock"):
        status(question, batch, staff, Question.STATUS_PUBLISHED)
    question.refresh_from_db()
    assert question.status == Question.STATUS_PENDING_REVIEW
