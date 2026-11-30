"""
groups/engines/agentic_coach.py

Fixes applied:
- FIX-06 (HIGH / BUG-05): The bare `except: pass` after requests.post()
  silently swallowed every possible failure mode (timeout, connection
  error, bad HTTP status, malformed JSON), leaving zero trace when the
  n8n webhook pipeline broke. Now each failure mode is caught
  separately, logged with context, and recorded on the log row so you
  can actually debug the coach pipeline.
- U1 (hidden-data leak): the outbound payload used to carry `username` and
  `error_logs=str(grade.results)` — the answer key (`expected_output`) and
  the program's output on every HIDDEN case, which a `print(input())`
  submission turns into the hidden inputs themselves. The payload is now
  built from an explicit allowlist (`PAYLOAD_KEYS`); nothing else can be
  sent, and the parameter that carried the raw grading object is gone.
  Failure logging records the exception CLASS only: exception text and
  tracebacks can carry the webhook URL (which may embed a secret token).
"""

import os
import time
import logging
import requests
from groups.models import AgenticCoachLog

logger = logging.getLogger(__name__)

#: The ONLY keys that may leave the server towards n8n. Built explicitly in
#: `build_coach_payload`; there is no path that copies a caller's dict.
PAYLOAD_KEYS = frozenset({
    "problem_id", "failed_attempts", "context", "code_snippet",
    "verdict_class", "visible_case_diffs",
})

#: Per-field cap for a visible-case diff, so a huge visible output cannot
#: turn the webhook into a bulk-export channel.
_VISIBLE_FIELD_LIMIT = 500


def visible_case_diffs(results):
    """
    The learner-visible cases among `results`, reduced to what a hint needs.

    A case is included ONLY when the grader marked it `visible: True` (the
    boolean, not a truthy value). The hidden suite never sets that flag, so
    hidden inputs, hidden expected outputs and the program's output on hidden
    inputs can never be selected here. Malformed input yields `[]`.
    """
    if not isinstance(results, (list, tuple)):
        return []
    diffs = []
    for entry in results:
        if not isinstance(entry, dict) or entry.get("visible") is not True:
            continue
        diffs.append({
            "case": entry.get("test_case"),
            "input": str(entry.get("input", ""))[:_VISIBLE_FIELD_LIMIT],
            "expected": str(entry.get("expected_output", ""))[:_VISIBLE_FIELD_LIMIT],
            "actual": str(entry.get("your_output", ""))[:_VISIBLE_FIELD_LIMIT],
        })
    return diffs


def _context_for(failed_attempts):
    if failed_attempts < 5:
        return "Student has failed 3 times. Generate a Socratic conceptual nudge without giving the exact answer."
    if failed_attempts < 7:
        return "Student has failed 5 times. Give them the pseudocode structure for this algorithm."
    return "Student has failed 7+ times. Give them a worked example with a full explanation."


def build_coach_payload(problem_id, failed_attempts, code_snippet,
                        verdict_class, visible_case_diffs):
    """
    The complete outbound payload, constructed field by field from the
    allowlist. No username, no user id, no grading results, no hidden data.
    """
    payload = {
        "problem_id": problem_id,
        "failed_attempts": failed_attempts,
        "context": _context_for(failed_attempts),
        "code_snippet": code_snippet,
        "verdict_class": str(verdict_class),
        "visible_case_diffs": list(visible_case_diffs or []),
    }
    # The literal above IS the allowlist; `test_coach_webhook_privacy` pins
    # it to PAYLOAD_KEYS so an added key fails a test instead of leaking.
    return payload


def _get_fallback_hint(failed_attempts: int) -> str:
    if failed_attempts < 5:
        return ("🧠 *Agentic Coach Insight (Nudge)*: I noticed you're struggling with the loop "
                "bounds. Try tracing the variables on a piece of paper for a small input like [1, 2].")
    elif failed_attempts < 7:
        return ("🧠 *Agentic Coach Insight (Pseudocode)*: Here is the structure you need:\n"
                "1. Initialize a pointer at 0.\n"
                "2. Loop through the array.\n"
                "3. If condition met, swap and increment pointer.")
    else:
        return ("🧠 *Agentic Coach Insight (Worked Example)*: Let's walk through the exact "
                "solution. We need to maintain two pointers. Here is a similar example showing "
                "how to structure your `while` loop...")


def trigger_agentic_coach(user, problem_id, code_snippet, failed_attempts,
                          verdict_class, visible_case_diffs=()):
    """
    Triggers the n8n webhook that runs the Gemini AI agent.
    If N8N_WEBHOOK_URL is not set, or the webhook fails for any reason,
    gracefully falls back to a mock Socratic hint — but every failure mode
    is logged instead of silently swallowed.

    There is deliberately no parameter for raw grading results (U1): the
    caller passes the verdict class and the already-filtered visible-case
    diffs, and `build_coach_payload` is the only thing that is sent.
    """
    webhook_url = os.environ.get('N8N_WEBHOOK_URL')

    payload = build_coach_payload(
        problem_id=problem_id,
        failed_attempts=failed_attempts,
        code_snippet=code_snippet,
        verdict_class=verdict_class,
        visible_case_diffs=visible_case_diffs,
    )

    mocked_hint = ""
    hint_source = "fallback"
    webhook_latency_ms = None

    if webhook_url:
        start = time.monotonic()
        # Failure logging names the exception CLASS and never its text or a
        # traceback: requests' messages and tracebacks embed the request URL,
        # and the webhook URL may carry a secret path token.
        try:
            response = requests.post(webhook_url, json=payload, timeout=10)
            webhook_latency_ms = round((time.monotonic() - start) * 1000, 2)
            response.raise_for_status()  # raises HTTPError on 4xx/5xx
            n8n_data = response.json()
            mocked_hint = n8n_data.get("hint", "")
            if mocked_hint:
                hint_source = "llm"

        except requests.exceptions.Timeout:
            logger.warning(
                "[AgenticCoach] n8n webhook TIMEOUT after 10s for user=%s problem=%s",
                user.id, problem_id
            )
        except requests.exceptions.ConnectionError as e:
            logger.error("[AgenticCoach] n8n CONNECTION ERROR (%s) for user=%s problem=%s",
                         type(e).__name__, user.id, problem_id)
        except requests.exceptions.HTTPError as e:
            logger.error("[AgenticCoach] n8n HTTP ERROR %s for user=%s problem=%s",
                         getattr(e.response, 'status_code', 'unknown'), user.id, problem_id)
        except (ValueError, KeyError) as e:
            # ValueError covers response.json() decode failures
            logger.error("[AgenticCoach] n8n returned malformed JSON (%s) for user=%s problem=%s",
                         type(e).__name__, user.id, problem_id)
        except Exception as e:
            # Last-resort catch — still logged, never silent.
            logger.error("[AgenticCoach] Unexpected error calling n8n (%s) for user=%s problem=%s",
                         type(e).__name__, user.id, problem_id)

    if not mocked_hint:
        mocked_hint = _get_fallback_hint(failed_attempts)

    AgenticCoachLog.objects.create(
        user=user,
        question_id=problem_id,
        failed_attempts_count=failed_attempts,
        generated_hint=mocked_hint,
        hint_source=hint_source,
        webhook_latency_ms=webhook_latency_ms,
        webhook_fired=bool(webhook_url),
    )

    return mocked_hint
