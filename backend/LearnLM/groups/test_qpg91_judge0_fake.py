"""
A deterministic, in-process fake of the Judge0 CE HTTP API (QP-G91 tests).

NEVER touches the network: it is handed to `Judge0Provider(http=...)` (or
`judge0_certification._http`) in place of `requests`. Submissions are
"executed" by an injected executor — by default a fixed Accepted "42" — so a
certification test can run the real probes end to end on a local
interpreter (`certification.LocalRunner`) while every request still goes
through the Judge0 wire format: base64 bodies wrapped at 60 columns, a
`201 {"token"}` create, In Queue / Processing polls, then the result.

Responses carry the pay-per-use RapidAPI headers observed 2026-12-11
(`X-RateLimit-Submissions-Limit: 0`, a NEGATIVE remaining count): normal
use, never a block.
"""

import base64

import requests

from common import languages

CE_HOST = "judge0-ce.p.rapidapi.com"

#: What the live CE deployment reported on 2026-12-11.
CE_RUNTIMES = {92: "Python (3.11.2)", 63: "JavaScript (Node.js 12.14.0)",
               62: "Java (OpenJDK 13.0.1)", 50: "C (GCC 9.2.0)",
               54: "C++ (GCC 9.2.0)"}

CE_CONFIG_INFO = {
    "cpu_time_limit": 5.0, "max_cpu_time_limit": 15.0,
    "wall_time_limit": 10.0, "max_wall_time_limit": 20.0,
    "memory_limit": 256000, "max_memory_limit": 512000,
    "stack_limit": 64000, "max_stack_limit": 128000,
    "enable_wait_result": False,
}

PAYG_HEADERS = {"X-RateLimit-Submissions-Limit": "0",
                "X-RateLimit-Submissions-Remaining": "-7"}

_NO_JSON = object()


def b64_wrapped(text):
    """Judge0's own encoding: base64, newline every 60 columns."""
    raw = base64.b64encode((text or "").encode("utf-8")).decode()
    return "\n".join(raw[i:i + 60] for i in range(0, len(raw), 60)) + \
        ("\n" if raw else "")


class Resp:
    def __init__(self, data=None, status=200, text=None, headers=None):
        self._data = data
        self.status_code = status
        self.text = text if text is not None else repr(data)
        self.headers = dict(PAYG_HEADERS, **(headers or {}))

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"{self.status_code} Client Error for url: "
                f"https://{CE_HOST}/submissions?base64_encoded=true",
                response=self)

    def json(self):
        if self._data is _NO_JSON:
            raise ValueError("Expecting value: line 1 column 1")
        return self._data


def not_json(status=200, text="<html>bad gateway</html>"):
    return Resp(_NO_JSON, status, text)


def accepted_42(source, language, stdin):
    return {"status_id": 3, "status": "Accepted", "stdout": "42\n",
            "stderr": "", "compile_output": ""}


class FakeJudge0:
    """
    `post`/`get` with the `requests` call shape. Hooks:

      on_post(n, payload)   -> None (normal) | Resp | Exception to raise
      on_poll(token, k)     -> None (normal) | Resp | Exception to raise
    """

    def __init__(self, host=CE_HOST, executor=accepted_42, pending=2,
                 runtimes=None, config_info=None, scheme="https"):
        self.base = f"{scheme}://{host}"
        self.executor = executor
        self.pending = pending
        self.runtimes = dict(CE_RUNTIMES if runtimes is None else runtimes)
        self.config_info = dict(CE_CONFIG_INFO if config_info is None
                                else config_info)
        self.calls = []
        self.payloads = []
        self.on_post = None
        self.on_poll = None
        self._results = {}
        self._pending = {}
        self._polls = {}

    # ── bookkeeping ──────────────────────────────────────────────────

    def count(self, method, kind=None):
        return sum(1 for c in self.calls if c["method"] == method
                   and (kind is None or c["kind"] == kind))

    @property
    def posts(self):
        return self.count("POST")

    @property
    def polls(self):
        return self.count("GET", "poll")

    def _record(self, method, url, headers, timeout, kind):
        assert url.startswith(self.base + "/"), url
        assert timeout is not None and timeout > 0, timeout
        self.calls.append({"method": method, "url": url,
                           "headers": dict(headers or {}),
                           "timeout": timeout, "kind": kind})

    # ── the API ──────────────────────────────────────────────────────

    def post(self, url, json=None, headers=None, timeout=None):
        self._record("POST", url, headers, timeout, "submit")
        self.payloads.append(dict(json or {}))
        n = self.posts
        override = self.on_post(n, json) if self.on_post else None
        if isinstance(override, BaseException):
            raise override
        if override is not None:
            return override
        lang = next(l for l in languages.REGISTRY
                    if l.judge0_id == json["language_id"])
        source = base64.b64decode(json["source_code"]).decode("utf-8")
        stdin = (base64.b64decode(json["stdin"]).decode("utf-8")
                 if json.get("stdin") else "")
        token = f"{n:08d}-1111-4222-8333-444455556666"
        self._results[token] = self.executor(source, lang.key, stdin)
        self._pending[token] = self.pending
        self._polls[token] = 0
        return Resp({"token": token}, 201)

    def get(self, url, headers=None, timeout=None):
        path = url[len(self.base):]
        if path.startswith("/submissions/"):
            self._record("GET", url, headers, timeout, "poll")
            token = path.split("/")[2].split("?")[0]
            self._polls[token] = self._polls.get(token, 0) + 1
            override = (self.on_poll(token, self._polls[token])
                        if self.on_poll else None)
            if isinstance(override, BaseException):
                raise override
            if override is not None:
                return override
            if self._pending.get(token, 0) > 0:
                self._pending[token] -= 1
                status = (1, "In Queue") if self._pending[token] else \
                    (2, "Processing")
                return Resp({"token": token, "stdout": None, "stderr": None,
                             "compile_output": None, "time": None,
                             "memory": None,
                             "status": {"id": status[0],
                                        "description": status[1]}})
            return Resp(self.terminal_body(token))
        self._record("GET", url, headers, timeout, "metadata")
        if path == "/about":
            return Resp({"version": "1.14.0"})
        if path == "/config_info":
            return Resp(dict(self.config_info))
        if path.startswith("/languages/"):
            language_id = int(path.rsplit("/", 1)[1])
            name = self.runtimes.get(language_id)
            if name is None:
                return Resp(None, 404, '{"error":"not found"}')
            return Resp({"id": language_id, "name": name,
                         "compile_cmd": None, "run_cmd": "run"})
        return Resp(None, 404, '{"error":"not found"}')

    def terminal_body(self, token):
        verdict = self._results[token]
        if "error" in verdict:
            verdict = {"status_id": 13, "status": "Internal Error"}
        return {"token": token,
                "status": {"id": verdict["status_id"],
                           "description": verdict.get("status", "")},
                "stdout": b64_wrapped(verdict.get("stdout") or "") or None,
                "stderr": b64_wrapped(verdict.get("stderr") or "") or None,
                "compile_output":
                    b64_wrapped(verdict.get("compile_output") or "") or None,
                "time": "0.01", "memory": 1024}
