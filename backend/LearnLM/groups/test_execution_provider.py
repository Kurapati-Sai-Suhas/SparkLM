"""
The Judge0 provider adapter (D-core Phase 1).

Against a FAKE transport only. Whether the RapidAPI deployment honours
`wait=true` (its `/config_info` says `enable_wait_result: false`) cannot be
established without a real submission, and the quota is zero: BLOCKED —
PROVIDER CAPACITY. These tests prove the adapter's behaviour in both modes and
that neither mode can turn a non-terminal answer into a verdict.
"""

import base64
import json

import pytest
import requests

from common import execution_config
from groups import execution_status as es
from groups.execution_provider import Judge0Provider, ProviderMetadataError


def b64(text):
    return base64.b64encode(text.encode()).decode()


class Response:
    def __init__(self, data=None, status=200, text=None):
        self._data = data
        self.status_code = status
        self.text = text if text is not None else json.dumps(data)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


def config(**env):
    # WAIT is opt-in since QP-G89 (the default is POLL); these tests exercise
    # the adapter's WAIT branch unless they ask for POLL explicitly.
    base = {"JUDGE0_API_KEY": "k", "JUDGE0_RESULT_MODE": "wait"}
    base.update(env)
    return execution_config.judge0_config(base)


def result(status_id, stdout="", token="tok-1"):
    return {"status": {"id": status_id, "description": "x"},
            "stdout": b64(stdout), "stderr": "", "compile_output": "",
            "time": "0.01", "memory": 100, "token": token}


# ═════════════════════════════════════════════════════════════
# WAIT (opt-in since QP-G89; the grading runner never uses it)
# ═════════════════════════════════════════════════════════════

def test_wait_mode_posts_once_and_decodes(monkeypatch):
    sent = {}

    def post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, json=json, headers=headers)
        return Response(result(3, "42"))

    monkeypatch.setattr(requests, "post", post)
    verdict = Judge0Provider(config()).execute("print(42)", 92, "1",
                                               limits={"cpu_time_limit": 2})

    assert "wait=true" in sent["url"]
    assert sent["json"]["wait"] is True
    assert sent["json"]["cpu_time_limit"] == 2
    assert sent["headers"]["X-RapidAPI-Key"] == "k"
    assert verdict["stdout"] == "42"
    assert verdict["status_id"] == 3
    assert verdict["token"] == "tok-1"
    assert verdict["result_mode"] == execution_config.RESULT_MODE_WAIT


def test_wait_mode_with_a_bare_token_is_not_a_verdict(monkeypatch):
    """What a provider that ignores wait=true would return."""
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: Response({"token": "tok-9"}))
    verdict = Judge0Provider(config()).execute("x", 92)

    run = es.classify_judge0(verdict)
    assert run.outcome == es.INVALID_PROVIDER_RESPONSE
    assert not run.attributable


@pytest.mark.parametrize("failure,category", [
    (requests.ConnectionError("refused"), "provider_unavailable"),
    (requests.Timeout("slow"), "provider_unavailable"),
])
def test_a_transport_failure_is_an_error_verdict(monkeypatch, failure,
                                                 category):
    def post(*args, **kwargs):
        raise failure

    monkeypatch.setattr(requests, "post", post)
    verdict = Judge0Provider(config()).execute("x", 92)

    assert verdict["judge0_category"] == category
    assert es.classify_judge0(verdict).outcome == es.PROVIDER_UNAVAILABLE


@pytest.mark.parametrize("status,body,category", [
    (429, '{"message":"Too many requests"}', "rate_limited"),
    (403, '{"message":"You are not subscribed to this API."}',
     "not_subscribed"),
    (503, "upstream down", "provider_unavailable"),
])
def test_an_http_refusal_is_classified(monkeypatch, status, body, category):
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: Response(None, status, body))
    assert Judge0Provider(config()).execute("x", 92)[
        "judge0_category"] == category


def test_an_unreadable_body_is_an_error_not_a_crash(monkeypatch):
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: Response(None, 200, "<html>"))
    verdict = Judge0Provider(config()).execute("x", 92)
    assert "error" in verdict


def test_a_self_hosted_provider_never_receives_the_rapidapi_key(monkeypatch):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(headers)
        return Response(result(3))

    monkeypatch.setattr(requests, "post", post)
    Judge0Provider(config(JUDGE0_URL="http://judge0.internal:2358")).execute(
        "x", 92)

    assert "X-RapidAPI-Key" not in seen


# ═════════════════════════════════════════════════════════════
# POLL (behind configuration; unverified against the real provider)
# ═════════════════════════════════════════════════════════════

def poll_transport(monkeypatch, statuses, token="tok-7"):
    calls = {"post": 0, "get": 0, "post_url": None}
    queue = list(statuses)

    def post(url, json=None, headers=None, timeout=None):
        calls["post"] += 1
        calls["post_url"] = url
        assert "wait" not in json
        return Response({"token": token})

    def get(url, headers=None, timeout=None):
        calls["get"] += 1
        assert url.endswith(f"/submissions/{token}?base64_encoded=true")
        return Response(result(queue.pop(0), "7", token))

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get", get)
    return calls


def test_poll_mode_polls_until_terminal(monkeypatch):
    calls = poll_transport(monkeypatch, [1, 2, 3])
    slept = []
    provider = Judge0Provider(config(JUDGE0_RESULT_MODE="poll"),
                              sleep=slept.append)

    verdict = provider.execute("x", 92)

    assert "wait=false" in calls["post_url"]
    assert calls == {**calls, "post": 1, "get": 3}
    assert len(slept) == 2
    assert verdict["status_id"] == 3 and verdict["stdout"] == "7"
    assert verdict["result_mode"] == execution_config.RESULT_MODE_POLL


def test_poll_mode_out_of_budget_is_a_retryable_failure_not_a_verdict(
        monkeypatch):
    poll_transport(monkeypatch, [2, 2, 2])
    provider = Judge0Provider(
        config(JUDGE0_RESULT_MODE="poll", JUDGE0_POLL_ATTEMPTS="3"),
        sleep=lambda _s: None)

    run = es.classify_judge0(provider.execute("x", 92))

    assert run.outcome == es.PROCESSING
    assert not run.attributable and run.retryable


def test_poll_mode_without_a_token_is_an_invalid_response(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: Response({}))
    verdict = Judge0Provider(config(JUDGE0_RESULT_MODE="poll")).execute(
        "x", 92)
    assert es.classify_judge0(verdict).outcome == \
        es.INVALID_PROVIDER_RESPONSE


# ═════════════════════════════════════════════════════════════
# Metadata
# ═════════════════════════════════════════════════════════════

def test_metadata_reads_are_gets(monkeypatch):
    seen = []

    def get(url, headers=None, timeout=None):
        seen.append(url)
        return Response({"version": "1.14.0"})

    def post(*args, **kwargs):
        raise AssertionError("metadata must never POST")

    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)
    provider = Judge0Provider(config())

    assert provider.about()["version"] == "1.14.0"
    provider.config_info()
    provider.language(62)
    assert [u.rsplit("/", 2)[-1] if "languages" not in u else u.rsplit(
        "/", 2)[-2] + "/" + u.rsplit("/", 1)[-1] for u in seen] == [
        "about", "config_info", "languages/62"]


@pytest.mark.parametrize("response", [
    Response(None, 404, '{"message":"Endpoint does not exist"}'),
    Response(["not", "a", "dict"]),
    Response(None, 200, "<html>"),
])
def test_unusable_metadata_raises(monkeypatch, response):
    monkeypatch.setattr(requests, "get", lambda *a, **k: response)
    with pytest.raises(ProviderMetadataError):
        Judge0Provider(config()).about()


# ═════════════════════════════════════════════════════════════
# Audit F2: any JSON body is classified, never a crash
# ═════════════════════════════════════════════════════════════

class RawBody:
    """A 200 response whose decoded JSON is exactly `body` (even null)."""

    status_code = 200

    def __init__(self, body):
        self._body = body
        self.text = json.dumps(body)

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


@pytest.mark.parametrize("body", [None, [], ["x"], "text", 3, True])
def test_a_non_object_body_is_an_invalid_response_in_wait_mode(
        monkeypatch, body):
    monkeypatch.setattr(requests, "post", lambda *a, **k: RawBody(body))
    verdict = Judge0Provider(config()).execute("x", 92)
    assert es.classify_judge0(verdict).outcome == \
        es.INVALID_PROVIDER_RESPONSE


@pytest.mark.parametrize("body", [None, ["tok"], "tok"])
def test_a_non_object_body_is_an_invalid_response_in_poll_mode(
        monkeypatch, body):
    monkeypatch.setattr(requests, "post", lambda *a, **k: RawBody(body))
    verdict = Judge0Provider(config(JUDGE0_RESULT_MODE="poll")).execute(
        "x", 92)
    assert es.classify_judge0(verdict).outcome == \
        es.INVALID_PROVIDER_RESPONSE


@pytest.mark.parametrize("body", [None, [], "text"])
def test_a_non_object_poll_reply_is_an_invalid_response(monkeypatch, body):
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: Response({"token": "t"}))
    monkeypatch.setattr(requests, "get", lambda *a, **k: RawBody(body))
    verdict = Judge0Provider(config(JUDGE0_RESULT_MODE="poll"),
                             sleep=lambda _s: None).execute("x", 92)
    assert es.classify_judge0(verdict).outcome == \
        es.INVALID_PROVIDER_RESPONSE


def test_a_response_cut_down_to_its_status_is_not_gradable(monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: Response(
        {"status": {"id": 3, "description": "Accepted"}, "token": "t"}))
    verdict = Judge0Provider(config()).execute("x", 92)
    assert es.classify_judge0(verdict).outcome == \
        es.INVALID_PROVIDER_RESPONSE


def test_no_request_ever_asks_the_provider_to_compare(monkeypatch):
    """The premise of F3: SparkLM compares; the provider never does."""
    sent = []

    def post(url, json=None, headers=None, timeout=None):
        sent.append(json)
        return Response(result(3))

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "get",
                        lambda *a, **k: Response(result(3)))
    Judge0Provider(config()).execute("x", 92, "1",
                                     limits={"cpu_time_limit": 2})
    Judge0Provider(config(JUDGE0_RESULT_MODE="poll"),
                   sleep=lambda _s: None).execute("x", 92, "1")
    assert sent and all("expected_output" not in payload for payload in sent)
