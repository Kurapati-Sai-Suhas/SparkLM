"""
The execution provider behind one interface (D-core Phase 1).

`coding_views._run_on_judge0` used to build the request, send it and decode
the reply inline. That code now lives here, as `Judge0Provider`, so that:

  * the result MODE is a provider capability, not an assumption. The RapidAPI
    deployment reports `enable_wait_result: false` (`/config_info`, observed
    2026-10-03) while every recorded Oracle run used `wait=true` and got a
    result back. Which one it honours today cannot be established without a
    submission, and the submission quota is zero — so WAIT stays the default,
    POLL (token, then GET until terminal) is available behind
    `JUDGE0_RESULT_MODE=poll`, and whichever mode is used, a response without
    a terminal status is classified by `execution_status` as a provider
    failure, never a verdict. POLL is unit-tested against a fake transport
    only: BLOCKED — PROVIDER CAPACITY for a real execution;
  * the provider's own metadata — version, configuration, each language's
    compile and run commands — is read by the same code that executes, for
    `execution_identity` to record;
  * a second provider (a self-hosted, image-pinned Judge0) is a configuration
    change: same class, a different `JUDGE0_URL`, and the RapidAPI key is
    never sent to it.

The verdict dict keeps the exact shape the grader, the Oracle and the quality
gate already consume (`status`, `status_id`, `stdout`, `stderr`,
`compile_output`, `time`, `memory`, or `error` + diagnostics), plus `token`
and `result_mode` for provenance.

QP-G91 (S12) adds the two halves of an asynchronous submission as separate
calls — `create_submission` (ONE POST, `wait=false`) and `poll_submission`
(GETs of that token only, never a POST) — for the Judge0 certification
runner (`groups.judge0_certification`), which owns the shared run deadline,
the submission cap and duplicate-submission prevention. Both are STRICT:
an output field that is not valid base64 is an invalid provider response,
never program output, and every provider text they return is sanitized
(`judge0_diagnostics.sanitize`). `execute` keeps its pre-QP-G91 behaviour.
"""

import base64
import binascii
import time

import requests

from common import execution_config
from groups import judge0_diagnostics

#: Judge0 statuses that mean "not finished yet".
_PENDING_STATUS_IDS = frozenset({1, 2})

#: What `Judge0Provider.submit` knows about the POST it just made (QP-G94,
#: GR-148). Recorded in the execution ledger; only ACCEPTED and TERMINAL
#: carry a result path, only NOT_SUBMITTED may be retried without an
#: operator, and UNKNOWN is never retried automatically.
SUBMIT_ACCEPTED = "ACCEPTED"
SUBMIT_TERMINAL = "TERMINAL"
SUBMIT_NOT_SUBMITTED = "NOT_SUBMITTED"
SUBMIT_UNKNOWN = "UNKNOWN"


class ProviderMetadataError(Exception):
    """A metadata endpoint did not answer with usable data."""


def _decode(value):
    if not value:
        return ""
    try:
        return base64.b64decode(value).decode("utf-8", errors="replace")
    except Exception:                                        # noqa: BLE001
        return value


def _failure(exc=None, *, status_code=None, body=""):
    """The `{"error": ...}` verdict, classified exactly as before."""
    if exc is not None and status_code is None:
        category, detail = judge0_diagnostics.classify(transport_error=exc)
    else:
        category, detail = judge0_diagnostics.classify(
            status_code=status_code, body=body)
    return {
        "error": judge0_diagnostics.describe(category, detail),
        "judge0_category": category,
        "judge0_detail": detail,
        "judge0_retryable": judge0_diagnostics.is_retryable(category),
    }


#: Fields a Judge0 submission response always carries. One that is ABSENT
#: (not merely null — an empty output is null) means the response was cut
#: down somewhere, and an Accepted run without its stdout cannot be graded.
_OUTPUT_FIELDS = ("stdout", "stderr", "compile_output")


def _verdict(data, result_mode):
    """
    The verdict dict for one response body. Total over ANY decoded JSON:
    a body that is not an object (null, a list, a string, a number) carries
    no status and is classified as an invalid response — it used to raise
    AttributeError here, a 500 instead of a provider failure (audit F2).
    """
    if not isinstance(data, dict):
        return {"status": "Unknown", "status_id": None, "stdout": "",
                "stderr": "", "compile_output": "", "time": None,
                "memory": None, "token": None, "result_mode": result_mode,
                "provider_body": type(data).__name__}
    status = data.get("status")
    status = status if isinstance(status, dict) else {}
    verdict = {
        "status": status.get("description", "Unknown"),
        "status_id": status.get("id"),
        "stdout": _decode(data.get("stdout")),
        "stderr": _decode(data.get("stderr")),
        "compile_output": _decode(data.get("compile_output")),
        "time": data.get("time"),
        "memory": data.get("memory"),
        "token": data.get("token"),
        "result_mode": result_mode,
    }
    missing = [name for name in _OUTPUT_FIELDS if name not in data]
    if missing:
        verdict["missing_fields"] = missing
    return verdict


class Judge0Provider:
    """One Judge0 deployment, as configured by `common.execution_config`."""

    def __init__(self, config=None, sleep=time.sleep, http=None):
        self.config = config or execution_config.judge0_config()
        self._sleep = sleep
        # The HTTP layer (QP-G91): `requests` unless a caller injects a fake.
        # Looked up at call time, so a test that patches `requests.post`
        # still intercepts the default.
        self._http = requests if http is None else http
        #: Requests made by THIS provider object, by kind. Submissions (POST)
        #: are what a pay-per-use plan bills; polls and metadata are not
        #: submissions and are reported separately.
        self.request_counts = {"metadata": 0, "submit": 0, "poll": 0}

    # ── execution ─────────────────────────────────────────────────────

    def execute(self, source_code, language_id, stdin="", limits=None):
        """
        Run `source_code` under `language_id` and return a verdict dict.

        Never raises for a provider problem: every failure comes back as an
        `{"error": ...}` verdict, as `_run_on_judge0` always returned.
        """
        payload = {
            "source_code": base64.b64encode(source_code.encode()).decode(),
            "language_id": language_id,
            "stdin": (base64.b64encode(stdin.encode()).decode()
                      if stdin else ""),
            "base64_encoded": True,
        }
        payload.update(limits or {})

        if self.config.result_mode == execution_config.RESULT_MODE_POLL:
            return self._execute_polling(payload)

        payload["wait"] = True
        try:
            response = self._http.post(
                f"{self.config.base_url}/submissions"
                f"?base64_encoded=true&wait=true",
                json=payload, headers=self.config.headers(),
                timeout=self.config.request_timeout_seconds)
            response.raise_for_status()
            return _verdict(response.json(),
                            execution_config.RESULT_MODE_WAIT)
        except requests.RequestException as exc:
            return self._failure_from(exc)
        except ValueError as exc:            # a body that is not JSON
            return _failure(status_code=200, body=f"unreadable body: {exc}")

    def _execute_polling(self, payload):
        mode = execution_config.RESULT_MODE_POLL
        try:
            response = self._http.post(
                f"{self.config.base_url}/submissions"
                f"?base64_encoded=true&wait=false",
                json=payload, headers=self.config.headers(),
                timeout=self.config.request_timeout_seconds)
            response.raise_for_status()
            body = response.json()
            token = body.get("token") if isinstance(body, dict) else None
        except requests.RequestException as exc:
            return self._failure_from(exc)
        except ValueError as exc:
            return _failure(status_code=200, body=f"unreadable body: {exc}")
        if not token:
            # No token and no result: nothing to poll. `execution_status`
            # classifies a verdict without a status as an invalid response.
            return {"token": None, "result_mode": mode, "status_id": None,
                    "status": "Unknown"}

        last = {"token": token, "result_mode": mode, "status_id": None,
                "status": "Unknown"}
        for attempt in range(self.config.poll_attempts):
            if attempt:
                self._sleep(self.config.poll_interval_seconds)
            try:
                polled = self._http.get(
                    f"{self.config.base_url}/submissions/{token}"
                    f"?base64_encoded=true",
                    headers=self.config.headers(),
                    timeout=self.config.request_timeout_seconds)
                polled.raise_for_status()
                last = _verdict(polled.json(), mode)
            except requests.RequestException as exc:
                return self._failure_from(exc)
            except ValueError as exc:
                return _failure(status_code=200,
                                body=f"unreadable body: {exc}")
            if last.get("status_id") not in _PENDING_STATUS_IDS:
                return last
        # Still queued/processing after the budget: returned as such, and
        # classified as a (retryable) provider failure — never a verdict.
        return last

    @staticmethod
    def _failure_from(exc):
        response = getattr(exc, "response", None)
        if response is None:
            return _failure(exc)
        return _failure(status_code=response.status_code, body=response.text)

    # ── metadata (GET only; never a submission) ───────────────────────

    def _get(self, path, timeout=None):
        self.request_counts["metadata"] += 1
        try:
            response = self._http.get(
                f"{self.config.base_url}{path}",
                headers=self.config.headers(),
                timeout=timeout or self.config.request_timeout_seconds)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise ProviderMetadataError(f"{path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ProviderMetadataError(f"{path}: not a JSON object")
        return data

    def about(self, timeout=None):
        return self._get("/about", timeout)

    def config_info(self, timeout=None):
        return self._get("/config_info", timeout)

    def language(self, language_id, timeout=None):
        return self._get(f"/languages/{int(language_id)}", timeout)

    # ── asynchronous submission, in two halves (QP-G91, S12) ──────────

    def create_submission(self, source_code, language_id, stdin="", *,
                          limits=None, timeout=None):
        """
        ONE `POST /submissions?base64_encoded=true&wait=false`.

        Returns `(token, verdict)`:
          (token, None)     the submission exists and must be POLLED by its
                            token — never submitted again;
          (token|None, v)   `v` is final: a terminal result carried by the
                            create response itself, or a provider failure
                            (`{"error": ...}`, sanitized).

        The payload never carries `wait`, `expected_output` or anything but
        the program, its stdin and the explicit `limits`.
        """
        _outcome, token, verdict = self.submit(
            source_code, language_id, stdin, limits=limits, timeout=timeout)
        return token, verdict

    def submit(self, source_code, language_id, stdin="", *, limits=None,
               timeout=None):
        """
        ONE POST, as `create_submission`, plus WHAT IS KNOWN about whether a
        billable submission now exists at the provider (QP-G94, GR-148):

          SUBMIT_ACCEPTED       a token came back; poll it, never re-POST
          SUBMIT_TERMINAL       the create response already carried a
                                terminal status (token, if any, included)
          SUBMIT_NOT_SUBMITTED  DEFINITELY no submission: the connection was
                                never established, or the provider refused
                                the request with a 4xx answer
          SUBMIT_UNKNOWN        the POST may have been accepted and its
                                answer was lost (read timeout, connection
                                dropped after sending, a 5xx from a gateway,
                                an unreadable 2xx body, a 2xx without a
                                token). Never resubmitted automatically: the
                                operator must reconcile (`judge0_ledger`).

        Returns `(outcome, token, verdict)`; the verdict is exactly the one
        `create_submission` returns.
        """
        payload = _submission_payload(source_code, language_id, stdin, limits)
        self.request_counts["submit"] += 1
        try:
            response = self._http.post(
                f"{self.config.base_url}/submissions"
                f"?base64_encoded=true&wait=false",
                json=payload, headers=self.config.headers(),
                timeout=timeout or self.config.request_timeout_seconds)
            response.raise_for_status()
            data = response.json()
        except requests.ConnectTimeout:
            # Never connected: nothing was sent, so nothing was created.
            return SUBMIT_NOT_SUBMITTED, None, _safe(_error(
                "provider_unavailable", "connection timed out",
                retryable=True))
        except requests.Timeout:
            return SUBMIT_UNKNOWN, None, _safe(_error(
                "provider_unavailable", "request timed out", retryable=True))
        except requests.RequestException as exc:
            response = getattr(exc, "response", None)
            outcome = (SUBMIT_NOT_SUBMITTED
                       if response is not None
                       and 400 <= response.status_code < 500
                       else SUBMIT_UNKNOWN)
            return outcome, None, _safe(self._failure_from(exc))
        except ValueError:
            return SUBMIT_UNKNOWN, None, _invalid(
                "submission response is not JSON")
        if not isinstance(data, dict):
            return SUBMIT_UNKNOWN, None, _invalid(
                "submission response is not an object")
        token = data.get("token")
        token = token if isinstance(token, str) and token else None
        status_id = _status_id(data)
        if status_id is not None and status_id not in _PENDING_STATUS_IDS:
            return SUBMIT_TERMINAL, token, strict_verdict(data, token)
        if token is None:
            return SUBMIT_UNKNOWN, None, _safe(_error(
                "protocol_failure",
                "submission accepted without a token or a terminal status",
                retryable=False))
        return SUBMIT_ACCEPTED, token, None

    def poll_submission(self, token, *, attempts, interval, deadline,
                        request_timeout):
        """
        GET the SAME submission until it is terminal. Never POSTs.

        Bounded twice: at most `attempts` GETs, and never past `deadline`
        (a `groups.grading_deadline.Deadline`). A 4xx reply — 401/403 (key),
        404 (token), 429 (rate or quota exhaustion), 400/422 — stops at once:
        polling again cannot help and only spends requests. Timeouts, 5xx and
        malformed or status-less bodies are retried within the bounds.
        Exhaustion is a retryable provider failure that still names no
        verdict; the token stays valid for a later re-poll.
        """
        url = (f"{self.config.base_url}/submissions/{token}"
               f"?base64_encoded=true&fields={_POLL_FIELDS}")
        last_problem = "still queued or processing"
        made = 0
        while made < attempts:
            if deadline.remaining() <= interval:
                last_problem = f"run deadline reached ({last_problem})"
                break
            self._sleep(interval)
            left = deadline.remaining()
            if left <= 0:
                last_problem = f"run deadline reached ({last_problem})"
                break
            made += 1
            self.request_counts["poll"] += 1
            try:
                polled = self._http.get(url, headers=self.config.headers(),
                                        timeout=min(request_timeout, left))
                polled.raise_for_status()
                data = polled.json()
            except requests.Timeout:
                last_problem = "poll timed out"
                continue
            except requests.RequestException as exc:
                response = getattr(exc, "response", None)
                if response is not None and 400 <= response.status_code < 500:
                    return _safe(self._failure_from(exc))
                last_problem = f"poll failed ({type(exc).__name__})"
                continue
            except ValueError:
                last_problem = "poll response is not JSON"
                continue
            if not isinstance(data, dict):
                last_problem = "poll response is not an object"
                continue
            status_id = _status_id(data)
            if status_id is None:
                last_problem = "poll response carries no status"
                continue
            if status_id in _PENDING_STATUS_IDS:
                last_problem = "still queued or processing"
                continue
            return strict_verdict(data, token)
        return _safe(_error("polling_deadline",
                            f"no terminal status after {made} polls: "
                            f"{last_problem}", retryable=True))


#: The fields a poll asks for: the result, never the submitted source.
_POLL_FIELDS = "token,stdout,stderr,compile_output,status,time,memory"


def _submission_payload(source_code, language_id, stdin, limits):
    payload = {
        "source_code": base64.b64encode(source_code.encode()).decode(),
        "language_id": int(language_id),
        "stdin": (base64.b64encode(stdin.encode()).decode()
                  if stdin else ""),
        "base64_encoded": True,
    }
    for name, value in (limits or {}).items():
        if name in ("wait", "expected_output") or name in payload:
            raise ValueError(f"{name!r} is not an execution limit")
        payload[name] = value
    return payload


def _status_id(data):
    status = data.get("status")
    return status.get("id") if isinstance(status, dict) else None


def _error(category, detail, *, retryable):
    from groups import judge0_diagnostics as diagnostics

    return {"error": diagnostics.describe(category, detail),
            "judge0_category": category, "judge0_detail": detail,
            "judge0_retryable": retryable}


def _invalid(detail):
    return _safe(_error("invalid_provider_response", detail, retryable=False))


def _safe(verdict):
    """An error verdict whose provider text is sanitized (URLs, queries,
    paths and token-like runs removed) before anyone stores or logs it."""
    out = dict(verdict)
    for key in ("error", "judge0_detail"):
        if key in out:
            out[key] = judge0_diagnostics.sanitize(out[key])
    return out


class InvalidBase64(ValueError):
    """An output field the provider claimed was base64 and is not."""


def strict_b64decode(value):
    """
    Decode one base64 output field, or raise `InvalidBase64`.

    Judge0 wraps its base64 at 60 columns, so whitespace is removed first;
    anything else outside the alphabet, or a bad length or padding, is the
    PROVIDER misbehaving. Program bytes that are not UTF-8 are program
    output and are decoded with replacement.
    """
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise InvalidBase64(f"a {type(value).__name__}, not base64 text")
    compact = "".join(value.split())
    try:
        raw = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidBase64(str(exc)) from exc
    return raw.decode("utf-8", errors="replace")


def strict_verdict(data, token=None):
    """
    The verdict for one TERMINAL submission body, or an invalid-response
    error when an output field is not valid base64 (QP-G91): the lenient
    `_decode` returns the raw text, which a comparator would then grade as
    if the program had printed it.
    """
    status = data.get("status") if isinstance(data.get("status"), dict) \
        else {}
    verdict = {
        "status": judge0_diagnostics.sanitize(
            status.get("description", "Unknown")),
        "status_id": status.get("id"),
        "time": data.get("time"),
        "memory": data.get("memory"),
        "token": data.get("token") or token,
        "result_mode": execution_config.RESULT_MODE_POLL,
    }
    for name in _OUTPUT_FIELDS:
        try:
            verdict[name] = strict_b64decode(data.get(name))
        except InvalidBase64:
            return _invalid(f"{name} is not valid base64")
    missing = [name for name in _OUTPUT_FIELDS if name not in data]
    if missing:
        verdict["missing_fields"] = missing
    return verdict
