"""
QP-G89 — the whole P2.7 authoring route, in sequence, on the merged tree.

One synthetic placeholder question goes through all fifteen steps of
`groups.p27_route.P27_ROUTE`, each through its REAL management command and
the database state each command leaves:

     1 preimage_capture         6 reference_create        11 question_review_record
     2 preimage_capture --freeze 7 reference_review       12 question_approve
     3 reseed_generate --emit   8 oracle_execute          13 question_status PENDING
     4 reseed_orchestrate       9 quality_gate --record   14 question_promote
     5 reseed_contract,         10 question_review        15 question_status PUBLISHED
       expand_hidden_tests

and then the same route with one defect injected at a time, each refused at
the step that owns it.

What this proves: the commands compose — each step's output is accepted by
the next, the gates refuse what they should, and the state transitions are
the documented ones. What it does NOT prove: Judge0 runtime fidelity. Every
execution goes to `judge0_stand_in`, which computes the answer from the
input in-process and never opens a socket; the LLM provider is the offline
`stub`. Five languages: the generated starter, the reference and the
verified language are Python only (GR-101); the suite cases are checked by
suite admission in every graded language, and C/C++ are RAW_STDIN.
"""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction

from groups import coding_views, execution_adapter, pre_image, reseed_generation
from groups.conftest import staff_account, tainted
from groups.models import (
    CodingPortal, Question, QuestionApproval, QualityRun, QuestionReview,
    ReferenceSolution, RemediationAction, ReseedLedger, Topic,
)

#: The operator's specification of the question (the offline stub formats
#: it; no LLM is reached).
SPECIFICATION = {
    "canonical_identity": {"source": "operator", "problem_number": "0"},
    "objective": "Count how many widgets in a list match a target value.",
    "required_operation": "Walk the list and count each element equal to the "
                          "target value, then return that count.",
    "input_semantics": "Two parameters: nums, a list of integers, and target, "
                       "the integer being matched against.",
    "output_semantics": "A single integer, the number of matching elements.",
    "constraints": "The list holds between 1 and 100 integers, each between "
                   "1 and 1000 inclusive.",
    "edge_cases": "A target absent from the list gives zero. Repeated values "
                  "are each counted.",
    "load_bearing": "Every element is examined and equality is exact.",
    "method_behaviour": "The method accepts the list and the target and "
                        "returns one integer. It does not print.",
    "provenance": "OPERATOR_SUPPLIED",
    "author": "QP-G89 lifecycle test",
    "written_at": "2026-12-06T00:00:00+00:00",
}

VARIADIC = ("class Solution:\n    def solve(self, *args, **kwargs):\n"
            "        pass")

#: Twelve cases (the floor), in the input format v1 admits for
#: (nums: list[int], target: int) in Python, JavaScript and Java.
CASES = [([1, 2, 2], 2), ([5], 5), ([5], 6), ([1, 1, 1, 1], 1),
         ([3, 4, 5], 9), ([7, 7, 8], 7), ([1000], 1000), ([2, 4, 6, 8], 4),
         ([9, 9, 9, 1], 1), ([1, 2, 3, 4, 5, 6], 3), ([10, 10], 10),
         ([4, 3, 4, 3, 4], 4)]


def stdin_of(nums, target):
    return f"{json.dumps(nums, separators=(',', ':'))}\n{target}"


def count_from(stdin):
    first, second = stdin.strip().split("\n")[:2]
    return str(json.loads(first).count(int(second)))


def judge0_stand_in(source, language, stdin=""):
    """The reference answers correctly; every mutant answers wrongly."""
    stdout = count_from(stdin) if "REFERENCE-G89" in source else "WRONG"
    return {"status_id": 3, "status": "Accepted", "stdout": stdout,
            "stderr": "", "compile_output": "", "token": "g89"}


@pytest.fixture
def world(db, monkeypatch, tmp_path):
    for name in ("JUDGE0_API_HOST", "JUDGE0_API_KEY", "JUDGE0_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JUDGE0_CPU_TIME_LIMIT", "2")
    monkeypatch.setattr(coding_views, "_run_on_judge0", judge0_stand_in)
    portal = CodingPortal.objects.create(name="G89 Lifecycle Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G89LifecycleTopic",
        defaults={"structure_type": "flat", "portal": portal})
    return Pipeline(topic, tmp_path)


class Pipeline:
    """The fifteen steps, each one real command. Accounts: an operator, a
    reviewer and an approver — three different staff accounts."""

    def __init__(self, topic, tmp_path, pk=9890):
        self.tmp = tmp_path
        self.operator = staff_account("g89-operator")
        self.reviewer = staff_account("g89-reviewer")
        self.approver = staff_account("g89-approver")
        self.question = Question.objects.create(
            id=pk, title="Widget Count", topic=topic, base_difficulty=1300.0,
            content=(f"<p>{Question.PLACEHOLDER_MARKER} "
                     f"<strong>Widget Count</strong> challenge.</p>"),
            boilerplate_code={"python": VARIADIC}, hidden_test_cases=[],
            hidden_wrapper_code={}, execution_contract_version="v1",
            status=Question.STATUS_DRAFT)
        self.batch_key = "g89-lifecycle"
        self.content_dir = tmp_path / "content"
        self.run = self.review = None

    # -- helpers ---------------------------------------------------------
    def refresh(self):
        self.question.refresh_from_db()
        return self.question

    def call(self, *argv):
        out = StringIO()
        call_command(*argv, stdout=out, stderr=out)
        return out.getvalue()

    def digest(self):
        return pre_image.live_digest(self.refresh())

    @property
    def batch(self):
        from groups.models import RemediationBatch
        return RemediationBatch.objects.get(batch_key=self.batch_key)

    # -- the route ---------------------------------------------------------
    def capture(self, batch_key=None):                              # 1, 2
        key = batch_key or self.batch_key
        self.call("preimage_capture", "--batch", key, "--questions",
                  str(self.question.pk), "--purpose", "QP-G89 lifecycle",
                  "--operator", self.operator.username, "--local", "--apply")
        self.call("preimage_capture", "--batch", key, "--freeze",
                  "--operator", self.operator.username, "--local", "--apply")

    def generate(self, batch_key=None, out_dir=None):              # 3
        specs = self.tmp / "specs"
        specs.mkdir(exist_ok=True)
        (specs / f"{self.question.pk}.spec.json").write_text(
            json.dumps(dict(SPECIFICATION, question_id=self.question.pk)),
            encoding="utf-8")
        self.call("reseed_generate", "--operator", self.operator.username,
                  "--out-dir", str(out_dir or self.content_dir),
                  "--spec-dir", str(specs), "--questions",
                  str(self.question.pk), "--batch",
                  batch_key or self.batch_key, "--provider", "stub",
                  "--emit", "--local")

    def orchestrate(self, content_dir=None):                       # 4
        self.call("reseed_orchestrate", "--batch", self.batch_key,
                  "--operator", self.operator.username, "--local",
                  "--content-dir", str(content_dir or self.content_dir),
                  "--apply", "--confirm", "--statement-alias", "default",
                  "--signature-alias", "default")
        return ReseedLedger.objects.filter(question=self.question).first()

    def contract(self):                                             # 5a
        self.call("reseed_contract", "--batch", self.batch_key,
                  "--question", str(self.question.pk), "--expect-digest",
                  self.digest(), "--reason", "g89", "--operator",
                  self.operator.username, "--local", "--apply")

    def suite(self, cases=None):                                    # 5b
        additions = cases if cases is not None else [
            {"stdin": stdin_of(nums, target),
             "expected_output": str(nums.count(target)),
             "category": "typical"} for nums, target in CASES]
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"question": self.question.pk,
                                    "labels": {}, "additions": additions}),
                        encoding="utf-8")
        self.call("expand_hidden_tests", "--batch", self.batch_key,
                  "--question", str(self.question.pk), "--plan", str(plan),
                  "--reason", "g89", "--operator", self.operator.username,
                  "--local", "--apply")

    def method_name(self):
        name, _parameters = execution_adapter.declared_signature(
            self.refresh().boilerplate_code["python"])
        return name

    def reference(self):                                            # 6, 7
        source = self.tmp / "reference.py"
        source.write_text(
            f"class Solution:  # REFERENCE-G89\n"
            f"    def {self.method_name()}(self, nums, target):\n"
            f"        return sum(1 for n in nums if n == target)\n",
            encoding="utf-8")
        self.call("reference_create", "--question", str(self.question.pk),
                  "--language", "python", "--source-file", str(source),
                  "--origin", ReferenceSolution.ORIGIN_HUMAN, "--operator",
                  self.operator.username, "--confirm")
        reference = ReferenceSolution.objects.get(question=self.question)
        for action, extra in (("submit", ()), ("approve", ("--confirm",)),
                              ("activate", ())):
            self.call("reference_review", action, str(reference.pk),
                      "--operator", self.operator.username, *extra)
        return reference

    def oracle(self):                                               # 8
        self.call("oracle_execute", "--question", str(self.question.pk),
                  "--execute", "--operator", self.operator.username)

    def quality(self, mutants=None):                                # 9
        # GR-115 (QP-G90): the gate, the review and the approval bind the
        # recorded version of the content; the version writer records it.
        from groups import question_versions
        question_versions.snapshot_legacy(
            Question.objects.get(pk=self.question.pk),
            label="test-g89-pipeline")
        name = self.method_name()
        spec = self.tmp / "quality.json"
        spec.write_text(json.dumps({
            "question": self.question.pk,
            "input_contract": {"description": "a list and a target"},
            "mutants": mutants or [
                {"identifier": "t1-always-zero", "tier": 1,
                 "description": "returns 0",
                 "source": f"class Solution:\n    def {name}(self, nums, "
                           f"target):\n        return 0\n"},
                {"identifier": "t2-length", "tier": 2,
                 "description": "returns the length",
                 "source": f"class Solution:\n    def {name}(self, nums, "
                           f"target):\n        return len(nums)\n"}]}),
            encoding="utf-8")
        self.call("quality_gate", "--question", str(self.question.pk),
                  "--operator", self.operator.username, "--spec", str(spec),
                  "--record")
        self.run = QualityRun.objects.filter(
            question=self.question).latest("pk")
        return self.run

    def artifact_digest(self):
        from groups import authoring_evidence
        from groups.management.commands import _question_trust as trust
        reference = ReferenceSolution.objects.get(question=self.question,
                                                  is_active=True)
        return trust.build(self.refresh(), reference,
                           authoring_evidence.outcome_of(self.run)).digest()

    def show_review(self):                                          # 10
        return self.call("question_review", "--question",
                         str(self.question.pk), "--operator",
                         self.reviewer.username, "--quality-run",
                         str(self.run.pk))

    def record(self, account=None, decision="accept", findings=""):  # 11
        argv = ["question_review_record", "--question",
                str(self.question.pk), "--operator",
                (account or self.reviewer).username, "--quality-run",
                str(self.run.pk), "--digest", self.artifact_digest(),
                "--decision", decision, "--confirm"]
        if findings:
            argv += ["--findings", findings]
        self.call(*argv)
        self.review = QuestionReview.objects.filter(
            question=self.question).latest("pk")
        return self.review

    def approve(self, account=None, review=None):                   # 12
        self.call("question_approve", "--question", str(self.question.pk),
                  "--operator", (account or self.approver).username,
                  "--quality-run", str(self.run.pk), "--review",
                  str((review or self.review).pk), "--digest",
                  self.artifact_digest(), "--confirm")

    def status(self, target):                                       # 13, 15
        self.call("question_status", "--batch", self.batch_key,
                  "--question", str(self.question.pk), "--to", target,
                  "--digest", self.digest(), "--reason", "g89",
                  "--operator", self.operator.username, "--local", "--apply")

    def promote(self):                                              # 14
        self.call("question_promote", "--question", str(self.question.pk),
                  "--operator", self.approver.username, "--confirm")

    def through_suite(self):
        self.capture()
        self.generate()
        ledger = self.orchestrate()
        assert ledger.stage == ReseedLedger.STAGE_SIGNATURE, ledger.last_error
        self.contract()
        self.suite()

    def through_quality(self):
        self.through_suite()
        self.reference()
        self.oracle()
        self.quality()

    def all_fifteen(self):
        self.through_quality()
        self.show_review()
        self.record()
        self.approve()
        self.status(Question.STATUS_PENDING_REVIEW)
        self.promote()
        self.status(Question.STATUS_PUBLISHED)


# ═════════════════════════════════════════════════════════════
# The valid question goes all the way
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_valid_question_traverses_all_fifteen_steps(world):
    world.all_fifteen()
    question = world.refresh()

    assert question.status == Question.STATUS_PUBLISHED
    assert question.trust_state == Question.TRUST_ORACLE_VERIFIED
    assert question.verified_language == "python"
    assert Question.PLACEHOLDER_MARKER not in question.content
    assert len(question.hidden_test_cases) == len(CASES)
    assert all(case.get("source") != pre_image.SOURCE_LLM_UNVERIFIED_TAG
               for case in question.hidden_test_cases)

    approval = QuestionApproval.objects.get(question=question)
    assert approval.promoted_at is not None
    assert approval.quality_run_id == world.run.pk
    assert approval.review_id == world.review.pk
    assert approval.reviewed_by_id == world.reviewer.pk != \
        approval.approved_by_id == world.approver.pk

    trail = list(RemediationAction.objects.filter(
        batch=world.batch, question=question).order_by("pk")
        .values_list("action_class", flat=True))
    assert trail == [
        RemediationAction.CLASS_STATEMENT_GENERATION,
        RemediationAction.CLASS_SIGNATURE_DECLARATION,
        RemediationAction.CLASS_CONTRACT_DECLARATION,
        RemediationAction.CLASS_SUITE_EXPANSION,
        RemediationAction.CLASS_STATUS_TRANSITION,
        RemediationAction.CLASS_STATUS_TRANSITION,
    ]
    # Every step's manifest-bound artifact is the one that landed.
    manifest = json.loads((world.content_dir / reseed_generation
                           .manifest_filename(question.pk))
                          .read_text(encoding="utf-8"))
    assert manifest["statement_sha256"] == \
        reseed_generation.text_sha256(question.content)


# ═════════════════════════════════════════════════════════════
# Each defect is refused at the step that owns it
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_a_manifest_from_another_batch_is_refused_at_orchestration(world):
    world.capture()
    world.capture(batch_key="g89-other")
    world.generate(batch_key="g89-other")
    ledger = world.orchestrate()
    assert ledger.stage == ReseedLedger.STAGE_FAILED
    assert "generated for batch" in ledger.last_error
    assert Question.PLACEHOLDER_MARKER in world.refresh().content


@pytest.mark.django_db
def test_an_altered_statement_is_refused_at_orchestration(world):
    world.capture()
    world.generate()
    statement = world.content_dir / f"{world.question.pk}.statement.html"
    statement.write_text(statement.read_text(encoding="utf-8") + "<p>x</p>",
                         encoding="utf-8")
    ledger = world.orchestrate()
    assert ledger.stage == ReseedLedger.STAGE_FAILED
    assert "not the one that was generated" in ledger.last_error


@pytest.mark.django_db
def test_a_suite_before_the_contract_is_refused(world):
    world.capture()
    world.generate()
    world.orchestrate()
    with pytest.raises(CommandError, match="CONTRACT_SET"):
        world.suite()
    assert world.refresh().hidden_test_cases == []


@pytest.mark.django_db
def test_a_suite_on_an_undeclared_signature_is_refused(world):
    world.capture()
    with pytest.raises(CommandError, match="no signature is declared"):
        world.suite()


@pytest.mark.django_db
def test_an_llm_tagged_case_is_refused_at_suite_authoring(world):
    world.capture()
    world.generate()
    world.orchestrate()
    world.contract()
    cases = tainted([{"stdin": stdin_of(nums, target),
                      "expected_output": str(nums.count(target)),
                      "category": "typical"} for nums, target in CASES])
    with pytest.raises(CommandError, match="llm_unverified"):
        world.suite(cases)
    assert world.refresh().hidden_test_cases == []


@pytest.mark.django_db
def test_a_stale_quality_run_is_refused_at_approval(world):
    world.through_quality()
    world.record()
    cases = list(world.refresh().hidden_test_cases)
    cases[0] = dict(cases[0], expected_output="999")
    Question.objects.filter(pk=world.question.pk).update(
        hidden_test_cases=cases)
    with pytest.raises(CommandError, match="STALE QUALITY RUN"):
        world.approve()
    assert not QuestionApproval.objects.exists()


@pytest.mark.django_db
def test_an_incomplete_campaign_is_refused_at_approval(world):
    world.through_quality()
    full = world.run
    name = world.method_name()
    world.quality(mutants=[{"identifier": "t1-always-zero", "tier": 1,
                            "description": "returns 0",
                            "source": f"class Solution:\n    def {name}("
                                      f"self, nums, target):\n"
                                      f"        return 0\n"}])
    shopped = world.run
    assert shopped.binding_digest == full.binding_digest
    with pytest.raises(CommandError, match="may not drop a measured mutant"):
        world.record()


@pytest.mark.django_db
def test_a_rejection_blocks_the_artifact(world):
    world.through_quality()
    world.record(account=staff_account("g89-rejecter"), decision="reject",
                 findings="case 3 is ambiguous")
    acceptance = world.record()
    with pytest.raises(CommandError, match="REJECTED this exact artifact"):
        world.approve(review=acceptance)


@pytest.mark.django_db
def test_the_reviewer_may_not_approve(world):
    world.through_quality()
    world.record()
    with pytest.raises(CommandError, match="independent reviewer"):
        world.approve(account=world.reviewer)


@pytest.mark.django_db
def test_a_published_question_cannot_be_edited_in_place(world):
    """Trusted content is immutable twice over: the reviewed writers refuse
    (QP-G88 choke point) and the database refuses (D-core trigger, 0058)."""
    world.all_fifteen()
    statement = world.tmp / "repair.html"
    statement.write_text("<p>A repaired statement.</p>", encoding="utf-8")
    with pytest.raises(CommandError, match="ORACLE_VERIFIED"):
        world.call("remediate_statement", "--batch", world.batch_key,
                   "--question", str(world.question.pk), "--content-file",
                   str(statement), "--reason", "g89", "--operator",
                   world.operator.username, "--local", "--apply")
    with pytest.raises(IntegrityError, match="ORACLE_VERIFIED"):
        with transaction.atomic():
            Question.objects.filter(pk=world.question.pk).update(
                content="<p>Raw edit.</p>")
    assert world.refresh().trust_state == Question.TRUST_ORACLE_VERIFIED


@pytest.mark.django_db
def test_the_deleted_legacy_entry_point_is_unknown(world):
    with pytest.raises(CommandError, match="Unknown command"):
        world.call("reseed_questions")
    assert Question.PLACEHOLDER_MARKER in world.refresh().content
