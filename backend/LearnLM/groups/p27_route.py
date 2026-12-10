"""
The P2.7 authoring route, as data (QP-G89).

Until QP-G89 this lived in the retired `reseed_questions` command, whose
only remaining job was to refuse and print it. D-core deleted that command
(no tool now creates or overwrites questions with an LLM), so the route moved
here unchanged: the fifteen steps over fourteen commands, each with the flags
that make it act, what it does and the earlier steps it depends on, and the
kind of each dependency (only CHECKED means the command itself refuses).

PURE: names and strings, no imports from Django or from any command, no
database and no provider. `test_qpg86b_legacy_reseed_retired` pins every
step and dependency against the commands' own code; QP-G89's end-to-end
lifecycle test runs the route in sequence on a synthetic question.
`ROUTE_NOTICE` is the operator-readable version (formerly the retirement
notice), with its disclosures.
"""

from typing import NamedTuple


#: How one step depends on an earlier one (QP-G86b.2). Only CHECKED means
#: the dependent command itself refuses when the earlier result is missing.
#:
#: QP-G87 removed the FILE kind ("reads a file from N, never checks where it
#: came from"). Its three uses were the two quality-report reads (GR-102) and
#: the content directory read by orchestration (GR-103); each now verifies
#: what step N recorded, so each became CHECKED and no FILE edge remains.
CHECKED = "checked"
IF_BATCH = "checked if --batch"
SOFT = "soft"
ORDER = "order"
DEPENDENCY_KINDS = (CHECKED, IF_BATCH, SOFT, ORDER)

#: How each kind is printed, with the earlier step numbers in place of {}.
#: Only CHECKED is printed as "checks".
KIND_LABELS = {
    CHECKED: "checks {}",
    IF_BATCH: "with --batch, checks {}",
    SOFT: "does not refuse without {}",
    ORDER: "must follow {}, unchecked",
}

#: What each kind means, in the order the notice explains them.
KIND_MEANINGS = {
    CHECKED: "the command itself refuses, or stops without acting, unless "
             "step N's result is there",
    IF_BATCH: "checked only when the optional --batch is given",
    SOFT: "nothing refuses; without step N the result is a failure instead",
    ORDER: "it must come after step N, but nothing checks that it did",
}


class Dependency(NamedTuple):
    """One earlier step this step depends on, and how."""
    on: str
    kind: str


class P27Step(NamedTuple):
    """One step: the command, the flags that make it act, what it does, and
    the earlier steps it depends on."""
    step: str
    command: str
    run: str
    does: str
    needs: tuple


#: The P2.7 route, in order. Read from the commands' code (QP-G86b.1),
#: classified (QP-G86b.2) and re-read after QP-G87 changed what steps 3, 5,
#: 9, 10, 12 and 14 check and added step 11. Every dependency is pinned, with
#: its kind and the kind of evidence behind it, in
#: `test_qpg86b_legacy_reseed_retired`. The `run` flags were read from each
#: command's argument parser. `reference` may run at any point before
#: `reference_review`; nothing in the code orders it against the authoring
#: steps. The route has never been run end to end on a real question.
P27_ROUTE = (
    P27Step(
        "capture", "preimage_capture",
        "--batch B --questions ID ... --purpose TEXT --operator U --apply; "
        "then --batch B --freeze --operator U --apply",
        "opens a remediation batch and captures each listed question's "
        "pre-image; the second run freezes the batch, after which its "
        "membership cannot change", ()),
    P27Step(
        "generate", "reseed_generate",
        "--spec-dir DIR --out-dir DIR --batch B --operator U --emit "
        "(without --emit nothing is written; --limit N, default 5, no "
        "maximum)",
        "writes <id>.statement.html and a Python <id>.starter.py from "
        "operator specifications, and a manifest naming the batch, the "
        "question, the pre-image, the contract, the generator and each "
        "file's sha256: files only, no database write. Pass the frozen "
        "batch: without --batch the manifest marks the files inapplicable "
        "and step 3 refuses them (GR-103). The formatter is a stub by "
        "default, or Gemini/Groq via --provider",
        (Dependency("capture", IF_BATCH),)),
    P27Step(
        "orchestrate", "reseed_orchestrate",
        "--batch B --operator U --content-dir DIR --statement-alias A "
        "--signature-alias A --apply (--limit N, default 5, 1-50)",
        "once a human has reviewed those files, applies them through "
        "reseed_statement and declare_signature (Python signatures only); "
        "refuses a batch that is not frozen, and fails any question whose "
        "manifest is missing, names another batch, question or pre-image, "
        "or whose files differ by a byte from what was generated (GR-103); "
        "stops at SIGNATURE_WRITTEN. Its closing message lists hidden tests "
        "before the contract: follow this route instead",
        (Dependency("capture", CHECKED), Dependency("generate", CHECKED))),
    P27Step(
        "contract", "reseed_contract",
        "--batch B --question Q --expect-digest D --reason TEXT --operator U "
        "--apply",
        "chooses the execution contract for a question the frozen batch "
        "holds; refuses until the Python signature is declared, and once any "
        "hidden test exists, so it must run before step 5 - which refuses a "
        "reseed candidate until it has (GR-105). A choice left at the "
        "default v1 by mistake may need a rollback",
        (Dependency("capture", CHECKED), Dependency("orchestrate", CHECKED))),
    P27Step(
        "suite", "expand_hidden_tests",
        "--batch B --question Q --plan PLAN --reason TEXT --operator U "
        "--apply (--expect-digest D optional)",
        "adds hidden test cases from a reviewed plan to a question the "
        "frozen batch holds a pre-image of. Before any language check it "
        "refuses unless a non-variadic Python signature and a supported "
        "contract are declared - for a reseed candidate, statement, "
        "signature AND contract recorded in this batch; otherwise the "
        "signature and contract the batch froze (GR-105). Then each case "
        "must bind in every graded language; C and C++ read raw stdin and "
        "are not validated",
        (Dependency("capture", CHECKED), Dependency("orchestrate", CHECKED),
         Dependency("contract", CHECKED))),
    P27Step(
        "reference", "reference_create",
        "--question Q --language L --source-file F --origin O --operator U "
        "--confirm (without --confirm it refuses; there is no dry run)",
        "stores a reference solution from a file, as DRAFT and inactive",
        ()),
    P27Step(
        "reference_review", "reference_review",
        "submit ID --operator U; approve ID --operator U --confirm; "
        "activate ID --operator U",
        "submit, approve, activate: only an approved, active, unchanged "
        "reference is canonical, and a question has exactly one",
        (Dependency("reference", CHECKED),)),
    P27Step(
        "oracle", "oracle_execute",
        "--question Q --execute --operator U",
        "runs every stored hidden case twice against the canonical "
        "reference on Judge0 and, with --execute, records each execution. "
        "Without --execute it still runs every case on Judge0, using quota, "
        "and records nothing. --execute refuses unless JUDGE0_CPU_TIME_LIMIT "
        "or JUDGE0_MEMORY_LIMIT is set (its message asks for both). A "
        "blocked run - no canonical reference, or no suite - runs no case "
        "and records nothing, and still exits 0. It cannot write expected "
        "outputs and does not "
        "decide who is right when it disagrees with a stored answer: a human "
        "adjudicates, then repairs the answer (remediate_hidden_tests) or "
        "replaces the reference, and the step is re-run. Its help text says "
        "no question-approval step exists; steps 10-12 are that step",
        (Dependency("suite", CHECKED),
         Dependency("reference_review", CHECKED))),
    P27Step(
        "quality", "quality_gate",
        "--question Q --operator U --spec SPEC --record",
        "runs the mutation quality gate against the stored suite on Judge0 "
        "and, with --record, writes ONE quality run bound to the statement, "
        "starters, contract, suite and canonical reference it measured - "
        "the only quality evidence steps 10-14 accept (GR-102). Without a "
        "canonical reference --record refuses before running anything. An "
        "empty or short suite is not refused: the run fails. A "
        "--structural-only run executes nothing and cannot be recorded; "
        "--report-out writes a file no step reads. Re-run after any change "
        "to what it measured",
        (Dependency("suite", SOFT), Dependency("reference_review", CHECKED))),
    P27Step(
        "review", "question_review",
        "--question Q --operator U --quality-run R",
        "read-only: shows the grading artifact, its digest and whether the "
        "quality run still describes it; lists as blockers every case "
        "without agreeing Oracle executions that match the stored answer "
        "and every way the run has gone stale. It records nothing: step 11 "
        "records the review",
        (Dependency("reference_review", CHECKED), Dependency("quality", SOFT))),
    P27Step(
        "record", "question_review_record",
        "--question Q --operator REVIEWER --quality-run R --digest D "
        "--decision accept --confirm (reject needs --findings TEXT)",
        "records the reviewer's decision on that exact digest and quality "
        "run. ACCEPT refuses while any blocker remains, while the run is "
        "stale or failing, or if the digest is not the live one; a "
        "rejection is recorded with its findings (GR-104)",
        (Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("quality", CHECKED),
         Dependency("review", ORDER))),
    P27Step(
        "approve", "question_approve",
        "--question Q --operator APPROVER --quality-run R --review V "
        "--digest D --confirm (without --confirm it refuses; --dry-run only "
        "prints the plan)",
        "records an approval of that digest, resting on that quality run "
        "and that ACCEPT review; it changes no trust field. It refuses "
        "while any blocker remains: missing or disagreeing Oracle evidence, "
        "a stale or failing quality run, a review that is missing, stale, "
        "rejecting, or recorded by the approving account (a second staff "
        "account is required), a content-quarantine entry, or an approval "
        "of this exact artifact already on record (GR-104)",
        (Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("quality", CHECKED),
         Dependency("record", CHECKED))),
    P27Step(
        "pending", "question_status",
        "--batch B --question Q --to PENDING_REVIEW --digest D --reason TEXT "
        "--operator U --apply",
        "moves a question the frozen batch holds out of DRAFT; it needs no "
        "Oracle or approval evidence, but promotion refuses a DRAFT question",
        (Dependency("capture", CHECKED),)),
    P27Step(
        "promote", "question_promote",
        "--question Q --operator U --confirm (without --confirm it refuses; "
        "--dry-run only prints the plan)",
        "sets trust_state ORACLE_VERIFIED and verified_language only if, at "
        "that moment, an approval exists, its schema and digest still match, "
        "the reference is canonical, the Oracle evidence resolves, the "
        "approved quality verdict passed and is still the one its bound "
        "quality run recorded, its review still accepts that digest and the "
        "status is not DRAFT. An approval recorded before QP-G87 names no "
        "quality run or review and is refused",
        (Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("quality", CHECKED),
         Dependency("record", CHECKED), Dependency("approve", CHECKED),
         Dependency("pending", CHECKED))),
    P27Step(
        "publish", "question_status",
        "--batch B --question Q --to PUBLISHED --digest D --reason TEXT "
        "--operator U --apply",
        "requires ORACLE_VERIFIED, status PENDING_REVIEW and the promoted "
        "approval, re-checked: its reference still canonical, its digest "
        "still matching, no artifact blocker, its quality run still bound "
        "and its review still accepting, exactly as promotion checks them; "
        "adaptive eligibility then holds in the verified language only",
        (Dependency("capture", CHECKED),
         Dependency("reference_review", CHECKED),
         Dependency("oracle", CHECKED), Dependency("quality", CHECKED),
         Dependency("record", CHECKED), Dependency("approve", CHECKED),
         Dependency("pending", CHECKED), Dependency("promote", CHECKED))),
)

_NUMBER = {step.step: number for number, step in enumerate(P27_ROUTE, 1)}


def _route_lines(number, step):
    """The step's line — number, command, dependencies, what it does — and
    its `run:` line."""
    parts = []
    for kind in DEPENDENCY_KINDS:
        numbers = sorted(_NUMBER[d.on] for d in step.needs if d.kind == kind)
        if numbers:
            listed = ", ".join(map(str, numbers))
            parts.append(KIND_LABELS[kind].format(listed))
    needs = f"[{'; '.join(parts)}] " if parts else ""
    return [f"{number:>2}. {step.command:<19} {needs}{step.does}",
            f"      run: {step.run}"]


#: The commands of the route, in order (`question_status` appears twice).
P27_WORKFLOW = tuple(step.command for step in P27_ROUTE)

ROUTE_NOTICE = "\n".join(
    ["The legacy reseed_questions command is gone (retired by QP-G86b, "
     "deleted by D-core). It created and updated questions, statements, "
     "starter code and hidden tests with an LLM.",
     "Author placeholder questions through the P2.7 route below, in this "
     "order. The list was checked against the commands' code; the route "
     "itself has never been run end to end.",
     "How to read it:",
     "  - run: gives the flags that make a step act. Without them most "
     "steps only print a plan, and a dry run is not a completed step: "
     "nothing it shows has been written, verified, approved or published. "
     "On production every --apply also needs --confirm; on any other "
     "database the batch commands need --local. Each command's database "
     "alias is in the README (Content-trust commands)."]
    + [f"  - [{KIND_LABELS[kind].format('N')}]: {KIND_MEANINGS[kind]}"
       for kind in DEPENDENCY_KINDS]
    + [line for number, step in enumerate(P27_ROUTE, start=1)
       for line in _route_lines(number, step)]
    + ["Know before you start:",
       "  - Python only (GR-101): the reviewed route generates and declares "
       "Python starters only. JavaScript, Java, C and C++ have no reviewed "
       "starter-authoring route yet.",
       "  - Two people (GR-104): steps 11 and 12 must be run by two "
       "different staff accounts. The account is the --operator name, "
       "which no command authenticates (GR-106): this proves two recorded "
       "accounts, not two people.",
       "  - Served before it is verified (GR-28): once a question has a real "
       "statement and hidden tests it is served as practice, whatever its "
       "status or trust, before any Oracle step has run.",
       "  - External services: reseed_generate may call Gemini or Groq; "
       "oracle_execute, with or without --execute, and quality_gate run "
       "code on Judge0 and use its quota."])
