# Canonical activation and reviewer separation (QP-G94)

Two rules introduced in QP-G94 (Agent A): the activation writer (GR-144) and
the three-person rule (GR-153). Code: `backend/LearnLM/groups/management/
commands/activate_version.py`, `backend/LearnLM/groups/authoring_evidence.py`;
tests: `groups/test_qpg94_activation.py`, `groups/test_qpg94_reviewer_separation.py`.

## Activation (GR-144)

A canonical `QuestionVersion` makes its question trusted, published or
eligible only when it is the question's CURRENT content BY ACTIVATION
(Phase A review E-01). `activate_version` is the one writer of
`VersionActivation`:

    python manage.py activate_version --version <id> [--question <id>] \
        --reason "<why>" --operator <staff username> \
        [--alias <alias>] [--local] [--apply --confirm]

* Dry run unless `--apply`; `--apply` needs `--confirm` on every database.
  Without `--local` the target must be the production database, where the
  role allow-list (`learnlm_activate_rw`), the INSERT probe and the deny-list
  apply (`_preimage_ops.ACTIVATION_*`).
* Writes exactly one row. Never promotes, publishes, approves, changes trust
  or status, or changes `SPARKLM_CANONICAL_SERVING`.

### What it re-proves (before the lock and again under it)

1. The id exists, belongs to `--question` when given, and is a PIPELINE
   (canonical) version; a legacy snapshot is never activated.
2. The version is intact: its manifest hashes to its digest; its artifact
   links are exactly the manifest's entries; every artifact exists and
   hashes to its digest; the manifest rebuilt NOW from the recorded spec
   (starters, harnesses, generator digests, graded-spec digest) equals the
   recorded one, so a version recorded under an older binding generator is
   refused (record a new version instead).
3. No newer canonical version of the question exists.
4. The question is not RETIRED or BLOCKED (GR-124).
5. The question is UNVERIFIED. A trusted question is demoted first
   (`question_demote`): trust describes the content it was proven on, and
   activation never makes other content current under it. (Canonical
   promotion requires UNVERIFIED anyway; `version_record_canonical` refuses
   a new version on a trusted question.)

### Idempotency and supersession

| latest activation of the question | activating version V |
|---|---|
| none, or legacy content (version NULL) | one new row |
| V itself | no-op success, no row ("already the active content") |
| an older version | one new row (supersession) |
| a newer version | refused ("OLDER VERSION") |

### Atomicity and concurrency

The checks and the insert share one transaction that first takes the
question row lock `FOR UPDATE` — the first lock `question_promote` takes,
same row, same order — through the SECURITY DEFINER function
`groups_lock_question_for_activation(bigint)` (migration 0067). Any row lock
in PostgreSQL needs UPDATE privilege on some column of the table, and the
activation role holds none on `groups_question`; the function is owned by
the table owner, has a pinned `search_path`, and EXECUTE is revoked from
PUBLIC (production grants it to the activation role only).

Every check is re-run on what is visible after the lock is granted. Two
concurrent activations serialise: the second sees the first's row and
writes nothing. A version recorded concurrently either committed before the
lock (seen; the older version is refused as stale) or commits afterwards.
The database enforces append-only (`groups_versionactivation_append_only_trg`,
UPDATE and DELETE refused), the question cross-link, the non-blank reason,
and the operator-identity trigger on `activated_by_id` (0065).

**Clock skew (lead fix for review G-03).** Readers take the activation in
force as the newest by `created_at`, which is the writing host's clock.
Under the lock the command refuses when this host's clock is not later than
the activation in force: a row written then would sort before it and never
be in force, although the command said "Activated". After the insert it
re-reads the activation in force and rolls back unless it is the new row.
Fix the host clock (NTP) and retry.

**The lock function (review G-09, accepted).**
`groups_lock_question_for_activation(bigint)` takes `FOR UPDATE` on
whichever question id it is given, so an EXECUTE grantee can hold any
question row for as long as its transaction lasts. That blocks promotion,
status changes and demotion of that question meanwhile. Only the
activation role holds EXECUTE. Its transaction is one short command. This
is a low-grade availability risk, documented and not changed.

### Consequence for serving

After activation the question is canonical-current. While
`SPARKLM_CANONICAL_SERVING` is OFF (owner decision D6) it is WITHHELD from
learners on every path: its legacy columns are no longer current and no
canonical binding is served. The plan prints this; the operator confirms it.

## Reviewer separation

Owner policy (approved in QP-G94): the technical reviewer
(`QuestionReview.reviewer`), the educational reviewer
(`EducationalReview.reviewer`) and the approver
(`QuestionApproval.approved_by`) are three different people — on the
canonical chain and on the legacy chain wherever an EducationalReview
exists. Where the rule and convenience conflict, the command refuses.

"Educational reviewer" means anyone who recorded an educational review of
the same CONTENT: every version of the question with the same content
digest (as the educational REJECT rule, review D-02), so re-recording
byte-identical content under a new version number does not escape it.

| when | refused |
|---|---|
| `question_review_record` ACCEPT | the operator recorded an educational review of this content, or approved it |
| `educational_review_record` ACCEPT | the operator recorded a technical review bound to this content |
| `educational_review_record` (any decision) | the operator approved this content (QP-G90 D-03, unchanged) |
| `question_approve` (both branches, preflight and under the lock) | the approver is the cited technical reviewer, or recorded an educational review of the content; or the cited technical reviewer recorded an educational review of it |
| `question_promote`, `question_status --to PUBLISHED`, canonical eligibility | the same three conditions, re-derived from the stored approval (`approval_version_problems`) |

Objections are never refused on these grounds: a technical REJECT or an
educational REJECT/REVISE is recorded whoever makes it, because refusing an
objection can only weaken the chain; it still blocks what it objects to.

Both recorders re-check under the advisory lock (47033, the version and its
identical-content siblings) that every EducationalReview insert also takes
(0065), so a technical and an educational ACCEPT recorded at the same moment
by one person cannot both pass; approval, promotion and publication
re-check in any case.

The rule binds staff ACCOUNTS. It names people only as far as accounts are
people: with operator identity enforced (GR-106, `docs/OPERATOR_IDENTITY.md`)
each account is proven by its personal database login.
