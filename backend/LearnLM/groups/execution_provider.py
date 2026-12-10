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
"""

import base64
import time

import requests

from common import execution_config
from groups import judge0_diagnostics

#: Judge0 statuses that mean "not finished yet".
_PENDING_STATUS_IDS = frozenset({1, 2})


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

    def __init__(self, config=None, sleep=time.sleep):
        self.config = config or execution_config.judge0_config()
        self._sleep = sleep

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
            response = requests.post(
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
            response = requests.post(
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
                polled = requests.get(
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

    def _get(self, path):
        try:
            response = requests.get(f"{self.config.base_url}{path}",
                                    headers=self.config.headers(),
                                    timeout=self.config.request_timeout_seconds)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise ProviderMetadataError(f"{path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ProviderMetadataError(f"{path}: not a JSON object")
        return data

    def about(self):
        return self._get("/about")

    def config_info(self):
        return self._get("/config_info")

    def language(self, language_id):
        return self._get(f"/languages/{int(language_id)}")
