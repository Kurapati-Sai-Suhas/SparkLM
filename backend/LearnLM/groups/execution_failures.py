"""
Recording provider failures without letting them become learner results
(D-core Phase 0).

A provider fault is answered with a 503 and persists NOTHING about the learner
— that is the fix. This module is the one thing that IS persisted: an
`ExecutionFailure` row, so the fault is observable. Best-effort by design: a
failure to log a failure must never turn a 503 into a 500, so every error here
is logged and swallowed.
"""

import logging

from groups import judge0_diagnostics

logger = logging.getLogger(__name__)


def record(context, error, *, user=None, question_id=None, language=""):
    """
    Log and persist one `GradingUnavailable` (or anything carrying the same
    attributes). Never raises.
    """
    outcome = getattr(error, "outcome", "") or ""
    status_id = getattr(error, "provider_status_id", None)
    category = getattr(error, "category", "") or ""
    retryable = bool(getattr(error, "retryable", False))
    case_index = getattr(error, "case_index", None)
    # Sanitized like the operator log (GR-75, reconciled in QP-G89): a
    # provider body or transport error can name a host, a path, a query
    # string or a token, and this row is persisted.
    detail = judge0_diagnostics.sanitize(
        str(getattr(error, "details", "") or ""))[:300]

    logger.warning(
        "execution.provider_failure context=%s outcome=%s status_id=%s "
        "category=%s retryable=%s question=%s language=%s case=%s",
        context, outcome, status_id, category, retryable, question_id,
        language, case_index)

    try:
        from django.db import transaction

        from groups import execution_identity
        from groups.models import ExecutionFailure

        identity, _assurance = execution_identity.current_identity(language)

        # A savepoint, so a failed insert cannot poison an enclosing
        # transaction the caller still needs.
        with transaction.atomic():
            ExecutionFailure.objects.create(
                runtime_identity=identity,
                context=context,
                user=user if getattr(user, "pk", None) else None,
                question_id=question_id,
                language=(language or "")[:20],
                outcome=outcome[:32],
                provider_status_id=(
                    status_id if isinstance(status_id, int)
                    and not isinstance(status_id, bool) else None),
                category=category[:32],
                retryable=retryable,
                case_index=case_index,
                detail=detail,
            )
    except Exception:                                        # noqa: BLE001
        logger.exception("execution.provider_failure could not be recorded")
