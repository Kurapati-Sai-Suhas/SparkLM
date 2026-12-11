"""
QP-G90 (GR-125) — the reverse guard on D-core evidence.

`0059_merge_qpg88_dcore` refuses a reversal while QP-G87/QP-G88 evidence
exists, but D-core's own reverses (0055–0058) carry no data guard: on a
database with no QualityRun or QuestionReview row, `migrate groups 0059` or
lower dropped D-core's tables and columns without a word (QP-G89, Agent E M5).

`0061_dcore_reverse_guard` is a forward no-op whose reverse refuses while any
D-core evidence exists. These tests pin three things:

  * WHAT is guarded is derived from the D-core migrations' own operations —
    every table they create and every column they add to an older table —
    so a guard that forgets a table fails here, not in production;
  * each evidence category, alone, makes the reverse refuse, and an empty
    database (or one holding only pre-D-core legacy rows, which a reversal
    does not touch) reverses;
  * the node sits on the single leaf and its forward does nothing.

The reverse function is called directly here (fast, transactional). The
real `migrate groups 0059` against a disposable database is in the opt-in
module `migration_probes/` (see its README).
"""

import hashlib
import importlib
import types
import uuid

import pytest
from django.apps import apps as django_apps
from django.db.migrations import operations as migration_ops
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.loader import MigrationLoader

GUARD_MODULE = "groups.migrations.0061_dcore_reverse_guard"
GUARD = ("groups", "0061_dcore_reverse_guard")

#: The D-core chain and the D-core migration after the merge (QP-G89).
DCORE_MIGRATIONS = (
    "0055_dcore_phase0_safety",
    "0056_dcore_phase1_execution_provenance",
    "0057_dcore_phase3_versions_and_evidence",
    "0058_dcore_audit_integrity_guards",
    "0060_educational_review_checks",
)


def guard():
    return importlib.import_module(GUARD_MODULE)


def reverse(alias="default"):
    """Run 0061's reverse exactly as RunPython would, on live models."""
    editor = types.SimpleNamespace(
        connection=types.SimpleNamespace(alias=alias))
    guard().refuse_reversal_while_dcore_evidence_exists(django_apps, editor)


# ═════════════════════════════════════════════════════════════
# The graph
# ═════════════════════════════════════════════════════════════

def test_0061_follows_0060_and_lies_on_the_path_to_the_single_leaf():
    """Not hard-coded as THE leaf: later migrations may follow it. What
    matters is that every D-core migration is below it and it is below the
    leaf, so any backward plan reaching D-core unapplies 0061 first."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    assert loader.detect_conflicts() == {}
    leaves = [node for node in loader.graph.leaf_nodes()
              if node[0] == "groups"]
    assert len(leaves) == 1, leaves
    assert GUARD in loader.graph.forwards_plan(leaves[0])
    assert [parent.key for parent in loader.graph.node_map[GUARD].parents] \
        == [("groups", "0060_educational_review_checks")]
    below = loader.graph.forwards_plan(GUARD)
    for name in DCORE_MIGRATIONS:
        assert ("groups", name) in below, name


def test_the_forward_is_a_no_op_and_the_reverse_is_the_guard():
    module = guard()
    operations = module.Migration.operations
    assert len(operations) == 1
    operation = operations[0]
    assert isinstance(operation, migration_ops.RunPython)
    assert operation.code is migration_ops.RunPython.noop
    assert operation.reverse_code is \
        module.refuse_reversal_while_dcore_evidence_exists
    assert operation.reversible


def test_the_guard_covers_every_table_and_column_dcore_creates():
    """Derived from the operations, not restated: a D-core table or column
    the guard does not name is a reversal that drops evidence silently."""
    loader = MigrationLoader(None, ignore_no_migrations=True)
    created, added = set(), set()
    for name in DCORE_MIGRATIONS:
        for operation in loader.disk_migrations[("groups", name)].operations:
            if isinstance(operation, migration_ops.CreateModel):
                created.add(operation.name_lower)
            elif isinstance(operation, migration_ops.AddField):
                added.add((operation.model_name_lower, operation.name))
            elif isinstance(operation, (migration_ops.RemoveField,
                                        migration_ops.DeleteModel,
                                        migration_ops.RenameField,
                                        migration_ops.RenameModel)):
                pytest.fail(f"{name} {operation.describe()}: a destructive "
                            f"forward operation needs its own analysis")

    module = guard()
    tables = {model for model, _why in module.GUARDED_TABLES}
    columns = {(model, field) for model, field, _empty, _why
               in module.GUARDED_COLUMNS}
    assert created == tables, (created ^ tables)
    # A column added to a D-core table is covered by its table's guard.
    assert {pair for pair in added if pair[0] not in tables} == columns
    # Every entry says WHY it is evidence.
    for entry in module.GUARDED_TABLES + module.GUARDED_COLUMNS:
        assert len(entry[-1]) > 20, entry


# ═════════════════════════════════════════════════════════════
# The reverse, per evidence category
# ═════════════════════════════════════════════════════════════

PYTHON = "class Solution:\n    def f(self, x: int) -> int:\n        pass\n"


def make_question():
    from groups.models import CodingPortal, Question, Topic

    portal = CodingPortal.objects.create(name=f"G90C {uuid.uuid4().hex[:6]}")
    topic = Topic.objects.create(name=f"G90C{uuid.uuid4().hex[:6]}",
                                 structure_type="flat", portal=portal)
    return Question.objects.create(
        title="Guarded", content="<p>Return x.</p>", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        boilerplate_code={"python": PYTHON}, hidden_wrapper_code={})


def make_user():
    from django.contrib.auth import get_user_model

    tag = uuid.uuid4().hex[:8]
    return get_user_model().objects.create_user(
        username=f"g90c-{tag}", email=f"g90c-{tag}@sparklm.test",
        password="pw-g90c-12345678")


def make_identity():
    from groups.models import RuntimeIdentity

    return RuntimeIdentity.objects.create(
        identity_digest=uuid.uuid4().hex * 2, schema_version=1,
        provider="judge0-ce", provider_host="127.0.0.1",
        language_key="python", language_id=71, policy_match=False,
        assurance="UNKNOWN")


def make_version():
    from groups import question_versions

    version, _created = question_versions.snapshot_legacy(make_question(),
                                                          label="g90c")
    return version


def legacy_oracle_row(source_class=""):
    """An OracleExecution row; `source_class` '' is the pre-D-core shape."""
    from django.utils import timezone

    from groups import provenance
    from groups.conftest import approved_reference
    from groups.models import OracleExecution

    question = make_question()
    reference = approved_reference(question)
    # Built as `provenance.record_execution` builds it, plus `source_class`,
    # which that writer does not take yet (a Phase 5 writer will).
    OracleExecution(
        question=question, reference=reference,
        reference_source_hash=reference.source_hash, language="python",
        case_digest=provenance.case_identity("1"),
        input_digest=provenance.input_identity("1"), produced_output="1",
        output_digest=provenance.output_identity("1"),
        execution_contract_version="v1", status="SUCCESS",
        executed_at=timezone.now(), executor={},
        provenance_schema_version=OracleExecution.PROVENANCE_SCHEMA_VERSION,
        source_class=source_class).save()


def legacy_submission(**provenance):
    from groups.models import CodeSubmission

    return CodeSubmission.objects.create(
        user=make_user(), question=make_question(), language="python",
        code="x", status="accepted", **provenance)


def _execution_failure():
    from groups.models import ExecutionFailure
    ExecutionFailure.objects.create(context="SUBMIT", outcome="PROVIDER_DOWN",
                                    retryable=True)


def _idempotency_key():
    from groups.models import SubmissionIdempotencyKey
    SubmissionIdempotencyKey.objects.create(user=make_user(), key="g90c",
                                            request_digest="0" * 64)


def _runtime_observation():
    from groups.models import RuntimeObservation
    RuntimeObservation.objects.create(identity=make_identity(),
                                      source="METADATA_PROBE")


def _artifact():
    from groups.models import Artifact
    content = "g90c artifact"
    Artifact.objects.create(
        digest=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        kind="LEGACY_CONTENT", media_type="text/html", content=content,
        size_bytes=len(content))


def _certification():
    from groups.models import CertificationEvidence
    CertificationEvidence.objects.create(
        version=make_version(), language="python", probe="ROUND_TRIP",
        outcome="PASS", harness_digest="0" * 64, generator_digest="0" * 64)


def _adequacy():
    from groups.models import AdequacyReport
    AdequacyReport.objects.create(
        version=make_version(), policy_version="g90c", risk_tier=1,
        comparator={}, mutants_total=0, mutants_killed=0,
        mutants_survived=0, mutants_equivalent=0, mutants_unmeasured=0,
        verdict="PASS")


def _educational_review():
    from groups.models import EducationalReview
    EducationalReview.objects.create(version=make_version(),
                                     reviewer=make_user(), decision="ACCEPT",
                                     rubric={})


#: (category label the refusal must name, a factory that records ONLY that
#: kind of evidence — or, for versions, the rows one snapshot always writes).
CATEGORIES = [
    ("executionfailure", _execution_failure),
    ("submissionidempotencykey", _idempotency_key),
    ("runtimeidentity", make_identity),
    ("runtimeobservation", _runtime_observation),
    ("artifact", _artifact),
    ("questionversion", make_version),
    ("questionversionartifact", make_version),
    ("certificationevidence", _certification),
    ("adequacyreport", _adequacy),
    ("educationalreview", _educational_review),
    ("codesubmission.provenance_version",
     lambda: legacy_submission(provenance_version=1)),
    ("codesubmission.case_results",
     lambda: legacy_submission(case_results=[])),
    ("codesubmission.execution_attributable",
     lambda: legacy_submission(execution_attributable=False)),
    ("codesubmission.harness_digest",
     lambda: legacy_submission(harness_digest="0" * 64)),
    ("oracleexecution.source_class", lambda: legacy_oracle_row("H")),
]


@pytest.mark.django_db
def test_an_empty_database_reverses():
    reverse()


@pytest.mark.django_db
def test_pre_dcore_legacy_rows_do_not_block_a_reversal():
    """A reversal drops D-core columns that are NULL on legacy rows: nothing
    recorded is lost, so legacy submissions and Oracle rows do not block."""
    legacy_submission()
    legacy_oracle_row()
    reverse()


@pytest.mark.django_db
@pytest.mark.parametrize("label, record", CATEGORIES,
                         ids=[label for label, _record in CATEGORIES])
def test_each_evidence_category_alone_blocks_the_reversal(label, record):
    record()
    with pytest.raises(IrreversibleError) as refused:
        reverse()
    message = str(refused.value)
    assert "0061_dcore_reverse_guard" in message
    assert f"{label}=" in message, message


@pytest.mark.django_db
def test_the_census_counts_what_it_names():
    module = guard()
    _execution_failure()
    _execution_failure()
    legacy_submission(question_content_digest="0" * 64)
    counts = module.dcore_evidence_counts(django_apps, "default")
    assert counts["executionfailure"] == 2
    assert counts["codesubmission.question_content_digest"] == 1
    assert counts["questionversion"] == 0
    assert set(counts) == (
        {model for model, _why in module.GUARDED_TABLES}
        | {f"{model}.{field}" for model, field, _empty, _why
           in module.GUARDED_COLUMNS})
