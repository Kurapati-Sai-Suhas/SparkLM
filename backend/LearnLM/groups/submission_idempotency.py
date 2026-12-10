"""
Submission idempotency at the API boundary (D-core Phase 0).

A client that retries a Submit — a dropped connection, a double click, a 503
it was told to retry — sends the same `Idempotency-Key` header. The first
request grades and persists; every later request with that key and the SAME
payload gets the first request's response back without grading again, and a
request with that key and a DIFFERENT payload is refused.

The header is optional. Without it Submit behaves exactly as it always has.

── States (see `SubmissionIdempotencyKey`) ─────────────────────────────────

    claim()      no row          -> IN_PROGRESS (fresh)
                 COMPLETED       -> replay the stored response
                 IN_PROGRESS     -> 409 while fresh; taken over once stale
                 FAILED          -> IN_PROGRESS again (re-claimed)
    complete()   IN_PROGRESS     -> COMPLETED, inside the submission's own
                                    transaction, conditional on claim_token
    release()    IN_PROGRESS     -> FAILED (the provider could not grade)

`complete` is the only transition that matters for correctness, and it runs
inside `ProgressionService.apply_submission`'s transaction: if it cannot
complete the key (someone took a stale claim over), it raises and the whole
submission rolls back, so one key can never own two submissions.
"""

import hashlib
import json
import logging
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from groups.models import SubmissionIdempotencyKey

logger = logging.getLogger(__name__)

#: Opaque client token: UUIDs, ULIDs and the like. Eight characters minimum,
#: so a key cannot be guessed or collide by accident.
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")

#: An IN_PROGRESS claim older than this is assumed to belong to a request
#: that died. Grading is at most (cases x request timeout); ten minutes is
#: far beyond any real suite.
STALE_AFTER = timedelta(minutes=10)


class IdempotencyConflict(Exception):
    """The key cannot be used for this request. Carries the HTTP answer."""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class IdempotencyLost(Exception):
    """
    The claim was taken over before this request could complete it. Raised
    inside the submission transaction, which therefore rolls back.
    """


@dataclass(frozen=True)
class Claim:
    row_id: int
    claim_token: uuid.UUID
    #: Set when the key is already COMPLETED: the response to return as is.
    replay: dict = None


def request_digest(problem_id, language, code):
    """What the key is bound to: the question, the language and the code."""
    canonical = json.dumps(
        {"problem_id": str(problem_id), "language": str(language),
         "code": code}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _replay(row):
    if row.response is not None:
        return dict(row.response)
    # Completed but the full response was never stored (the process died
    # between commit and `store_response`). The submission still exists, so
    # the minimum truthful answer is which one.
    return {"submission_id": row.submission_id}


def claim(user, key, digest, now=None):
    """
    Claim `key` for this request, or explain why not.

    Returns a `Claim`. Raises `IdempotencyConflict` for a malformed key, a
    key reused with a different payload, or a key whose first request is
    still running.
    """
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise IdempotencyConflict(
            400, "idempotency_key_invalid",
            "Idempotency-Key must be 8-64 characters of letters, digits, "
            "'-' or '_'")
    now = now or timezone.now()

    try:
        with transaction.atomic():
            row = SubmissionIdempotencyKey.objects.create(
                user=user, key=key, request_digest=digest)
        return Claim(row.pk, row.claim_token)
    except IntegrityError:
        pass

    with transaction.atomic():
        row = (SubmissionIdempotencyKey.objects.select_for_update()
               .get(user=user, key=key))
        if row.request_digest != digest:
            raise IdempotencyConflict(
                422, "idempotency_key_reused",
                "this Idempotency-Key was already used for a different "
                "submission")
        if row.state == SubmissionIdempotencyKey.STATE_COMPLETED:
            return Claim(row.pk, row.claim_token, replay=_replay(row))
        if (row.state == SubmissionIdempotencyKey.STATE_IN_PROGRESS
                and row.updated_at > now - STALE_AFTER):
            raise IdempotencyConflict(
                409, "submission_in_progress",
                "a submission with this Idempotency-Key is still being "
                "graded; retry shortly")
        # FAILED, or an IN_PROGRESS claim abandoned long enough ago to be
        # presumed dead: take it over with a new token.
        row.state = SubmissionIdempotencyKey.STATE_IN_PROGRESS
        row.claim_token = uuid.uuid4()
        row.attempts += 1
        row.save(update_fields=["state", "claim_token", "attempts",
                                "updated_at"])
        return Claim(row.pk, row.claim_token)


def complete(claim_, submission, summary):
    """
    Mark the key COMPLETED for `submission`. MUST run inside the transaction
    that created the submission.

    Conditional on the claim token: if another request took the claim over,
    nothing matches and `IdempotencyLost` rolls the submission back.
    """
    updated = (SubmissionIdempotencyKey.objects
               .filter(pk=claim_.row_id,
                       state=SubmissionIdempotencyKey.STATE_IN_PROGRESS,
                       claim_token=claim_.claim_token)
               .update(state=SubmissionIdempotencyKey.STATE_COMPLETED,
                       submission_id=submission.pk,
                       submission_submitted_at=submission.submitted_at,
                       response=summary,
                       updated_at=timezone.now()))
    if updated != 1:
        raise IdempotencyLost(
            f"idempotency claim {claim_.row_id} was taken over before this "
            f"request could complete it")


def store_response(claim_, response):
    """
    Replace the stored summary with the full response. Best-effort and never
    raising: the key is already COMPLETED with a summary, so a failure here
    only makes a later replay shorter. A no-op without a claim.
    """
    if claim_ is None:
        return
    try:
        (SubmissionIdempotencyKey.objects
         .filter(pk=claim_.row_id, claim_token=claim_.claim_token,
                 state=SubmissionIdempotencyKey.STATE_COMPLETED)
         .update(response=response, updated_at=timezone.now()))
    except Exception:                                        # noqa: BLE001
        logger.exception("idempotency response could not be stored")


def release(claim_):
    """
    The provider could not grade: free the key so a retry can re-claim it.
    A no-op for no claim, or a claim that is no longer this request's.
    """
    if claim_ is None:
        return
    (SubmissionIdempotencyKey.objects
     .filter(pk=claim_.row_id, claim_token=claim_.claim_token,
             state=SubmissionIdempotencyKey.STATE_IN_PROGRESS)
     .update(state=SubmissionIdempotencyKey.STATE_FAILED,
             updated_at=timezone.now()))


@contextmanager
def held(claim_):
    """
    Hold `claim_` for the duration of a request, and free it on the way out
    whatever happened: a 503, a 409, an unexpected exception.

    Always releasing is safe because `release` only moves THIS request's
    IN_PROGRESS claim to FAILED: a key the request completed is COMPLETED
    (untouched), and a claim another request took over has a different token
    (untouched). The broad clean-up lives here so the view never needs an
    `except Exception`.
    """
    try:
        yield claim_
    finally:
        release(claim_)


def replay_for(user, key):
    """The stored response for a COMPLETED key, else None."""
    row = SubmissionIdempotencyKey.objects.filter(
        user=user, key=key,
        state=SubmissionIdempotencyKey.STATE_COMPLETED).first()
    return _replay(row) if row is not None else None
