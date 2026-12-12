"""
QP-G91 S12: the Judge0 certification runner, against a deterministic fake
of the HTTP layer (`test_qpg91_judge0_fake.FakeJudge0`). No test here makes
a network call: `requests` itself is a tripwire.
"""

import logging
import pathlib
import re

import pytest
import requests

from common import execution_config
from groups import execution_status as es
from groups import grading_deadline
from groups import judge0_certification as j0
from groups.execution_provider import Judge0Provider
from groups.test_qpg91_judge0_fake import (
    CE_HOST, FakeJudge0, Resp, b64_wrapped, not_json,
)

KEY = "test-key-not-real"
SOURCE = "print(42)"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached the real network layer")

    for name in ("get", "post", "put", "request"):
        monkeypatch.setattr(requests, name, refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(grading_deadline, "_clock", lambda: now[0])

    def sleep(seconds):
        now[0] += seconds

    monkeypatch.setattr(j0, "_sleep", sleep)
    return now


def ce_config(**env):
    base = {"JUDGE0_API_HOST": CE_HOST, "JUDGE0_API_KEY": KEY}
    base.update(env)
    return execution_config.judge0_config(base)


def runner_for(fake, monkeypatch, *, language="python", budget=10,
               deadline=900, config=None, strict=True):
    monkeypatch.setattr(j0, "_http", fake)
    return j0.Judge0CertificationRunner(
        language, max_submissions=budget, deadline_seconds=deadline,
        config=config or ce_config(), strict=strict)


def executor_with(status_id, stdout="", description="x", **fields):
    def run(source, language, stdin):
        return {"status_id": status_id, "status": description,
                "stdout": stdout, "stderr": fields.get("stderr", ""),
                "compile_output": fields.get("compile_output", "")}
    return run


# ═════════════════════════════════════════════════════════════
# Wire format: wait=false, approved headers, fixed limits
# ═════════════════════════════════════════════════════════════

def test_one_post_with_wait_false_then_polls_to_terminal(monkeypatch,
                                                         clock):
    fake = FakeJudge0(pending=2)
    runner = runner_for(fake, monkeypatch)

    verdict = runner(SOURCE, "python", "1 2\n")

    assert fake.posts == 1 and fake.polls == 3
    post = fake.calls[0]
    assert post["url"] == (f"https://{CE_HOST}/submissions"
                           f"?base64_encoded=true&wait=false")
    payload = fake.payloads[0]
    assert "wait" not in payload and "expected_output" not in payload
    assert payload["language_id"] == 92
    assert {k: payload[k] for k in j0.CERTIFICATION_LIMITS} == \
        j0.CERTIFICATION_LIMITS
    assert set(payload) == {"source_code", "language_id", "stdin",
                            "base64_encoded", *j0.CERTIFICATION_LIMITS}
    assert verdict["status_id"] == 3 and verdict["stdout"] == "42\n"
    assert "token" not in verdict
    assert runner.counts() == {"submissions": 1, "polls": 3, "metadata": 0,
                               "budget": 10}


def test_every_request_goes_to_the_configured_host_with_approved_headers(
        monkeypatch, clock):
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch)
    runner.observe()
    runner(SOURCE, "python")
    assert fake.calls
    for call in fake.calls:
        assert call["url"].startswith(f"https://{CE_HOST}/")
        assert call["headers"] == {"Content-Type": "application/json",
                                   "X-RapidAPI-Key": KEY,
                                   "X-RapidAPI-Host": CE_HOST}


def test_a_self_hosted_provider_never_receives_the_key(monkeypatch, clock):
    fake = FakeJudge0(host="judge0.internal:2358", scheme="http")
    runner = runner_for(fake, monkeypatch, config=ce_config(
        JUDGE0_URL="http://judge0.internal:2358"))
    runner(SOURCE, "python")
    assert all("X-RapidAPI-Key" not in c["headers"] for c in fake.calls)


def test_zero_and_negative_rate_headers_are_not_a_block(monkeypatch, clock):
    """Pay-per-use: limit 0 / remaining -7 is normal; only 429 stops."""
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch)
    for i in range(3):
        assert runner(SOURCE, "python", f"{i}\n")["status_id"] == 3
    assert fake.posts == 3


# ═════════════════════════════════════════════════════════════
# Status classification (unified QP-G89/U2a policy)
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("status_id,outcome", [
    (3, es.ACCEPTED), (5, es.TIME_LIMIT), (6, es.COMPILE_ERROR),
    (7, es.RUNTIME_ERROR), (8, es.RUNTIME_ERROR), (9, es.RUNTIME_ERROR),
    (10, es.RUNTIME_ERROR), (11, es.RUNTIME_ERROR), (12, es.RUNTIME_ERROR),
])
def test_program_statuses_are_returned_as_verdicts(monkeypatch, clock,
                                                   status_id, outcome):
    fake = FakeJudge0(executor=executor_with(status_id, "out"))
    runner = runner_for(fake, monkeypatch)
    verdict = runner(SOURCE, "python")
    assert es.classify_judge0(verdict).outcome == outcome
    assert not runner.incomplete


@pytest.mark.parametrize("status_id,outcome", [
    (4, es.INVALID_PROVIDER_RESPONSE),      # never requested (D2)
    (13, es.SYSTEM_ERROR), (14, es.EXEC_FORMAT_ERROR),
    (99, es.UNKNOWN_PROVIDER_STATUS),
])
def test_provider_statuses_interrupt_the_run(monkeypatch, clock, status_id,
                                             outcome):
    fake = FakeJudge0(executor=executor_with(status_id, "42"))
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.outcome == outcome
    assert runner.incomplete
    # Fatal: the next call makes no request at all.
    before = len(fake.calls)
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python", "other\n")
    assert len(fake.calls) == before


def test_non_strict_mode_returns_a_non_attributable_verdict(monkeypatch,
                                                            clock):
    fake = FakeJudge0(executor=executor_with(13))
    runner = runner_for(fake, monkeypatch, strict=False)
    verdict = runner(SOURCE, "python")
    assert not es.classify_judge0(verdict).attributable
    assert runner.incomplete


# ═════════════════════════════════════════════════════════════
# Malformed answers, base64, HTTP refusals, timeouts
# ═════════════════════════════════════════════════════════════

def test_malformed_create_json_interrupts(monkeypatch, clock):
    fake = FakeJudge0()
    fake.on_post = lambda n, payload: not_json()
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.outcome == es.PROVIDER_UNAVAILABLE
    assert fake.polls == 0


def test_a_create_without_token_or_status_interrupts(monkeypatch, clock):
    fake = FakeJudge0()
    fake.on_post = lambda n, payload: Resp({"id": 1}, 201)
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python")


def test_a_malformed_poll_is_re_polled_not_resubmitted(monkeypatch, clock):
    fake = FakeJudge0(pending=0)
    fake.on_poll = lambda token, k: not_json() if k == 1 else None
    runner = runner_for(fake, monkeypatch)
    assert runner(SOURCE, "python")["status_id"] == 3
    assert fake.posts == 1 and fake.polls == 2


@pytest.mark.parametrize("field", ["stdout", "stderr", "compile_output"])
def test_invalid_base64_is_a_provider_failure_not_output(monkeypatch, clock,
                                                         field):
    fake = FakeJudge0(pending=0)

    def poll(token, k):
        body = fake.terminal_body(token)
        body[field] = "!!not*base64!!"
        return Resp(body)

    fake.on_poll = poll
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.outcome == es.PROVIDER_UNAVAILABLE
    assert "base64" in caught.value.reason


def test_judge0_wrapped_base64_decodes(monkeypatch, clock):
    long_output = "x" * 200 + "\n"
    fake = FakeJudge0(executor=executor_with(3, long_output))
    runner = runner_for(fake, monkeypatch)
    assert "\n" in b64_wrapped(long_output).strip()
    assert runner(SOURCE, "python")["stdout"] == long_output


@pytest.mark.parametrize("status,body", [
    (401, '{"message":"Invalid API key. Go to https://docs.rapidapi.com"}'),
    (403, '{"message":"You are not subscribed to this API."}'),
    (429, '{"message":"Too many requests"}'),
    (503, "upstream down"),
])
def test_http_refusals_of_the_create_interrupt_without_retry(
        monkeypatch, clock, status, body):
    fake = FakeJudge0()
    fake.on_post = lambda n, payload: Resp(None, status, body)
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.outcome == es.PROVIDER_UNAVAILABLE
    assert not caught.value.retryable
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python")
    assert fake.posts == 1 and fake.polls == 0


@pytest.mark.parametrize("status", [401, 403, 404, 429])
def test_a_4xx_poll_stops_at_once(monkeypatch, clock, status):
    fake = FakeJudge0(pending=5)
    fake.on_poll = lambda token, k: Resp(None, status, '{"message":"no"}')
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python")
    assert fake.polls == 1


def test_a_provider_timeout_interrupts(monkeypatch, clock):
    fake = FakeJudge0()
    fake.on_post = lambda n, payload: requests.Timeout(
        f"HTTPSConnectionPool(host='{CE_HOST}'): Read timed out.")
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.outcome == es.PROVIDER_UNAVAILABLE
    assert CE_HOST not in caught.value.reason


# ═════════════════════════════════════════════════════════════
# Bounds: shared deadline, poll cap, submission cap
# ═════════════════════════════════════════════════════════════

def test_the_per_case_poll_cap_then_a_retry_re_polls_the_same_token(
        monkeypatch, clock):
    fake = FakeJudge0(pending=10 ** 6)
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python")
    assert caught.value.retryable
    assert fake.posts == 1 and fake.polls == j0.POLL_MAX_ATTEMPTS
    assert runner.incomplete

    # The provider finishes; the retry polls the SAME token, no new POST.
    fake._pending = {token: 0 for token in fake._pending}
    verdict = runner(SOURCE, "python")
    assert verdict["status_id"] == 3
    assert fake.posts == 1
    assert not runner.incomplete
    assert runner.budget.used == 1


def test_a_deliberate_repeat_after_completion_is_a_new_execution(
        monkeypatch, clock):
    """The Oracle runs each case twice to detect nondeterminism: a
    completed result must never be replayed as a second run."""
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch)
    runner(SOURCE, "python", "1\n")
    runner(SOURCE, "python", "1\n")
    assert fake.posts == 2
    tokens = {entry["token_sha256"] for entry in runner.ledger}
    assert len(tokens) == 2


def test_a_retry_of_a_failed_poll_never_reposts(monkeypatch, clock):
    fake = FakeJudge0(pending=0)
    fake.on_poll = lambda token, k: Resp(None, 503, "busy")
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python", "1\n")
    assert caught.value.retryable and fake.posts == 1
    fake.on_poll = None
    assert runner(SOURCE, "python", "1\n")["status_id"] == 3
    assert fake.posts == 1 and not runner.incomplete


def test_the_shared_deadline_spans_every_submission(monkeypatch, clock):
    fake = FakeJudge0(pending=5)        # 6 polls x 0.5 s per submission
    runner = runner_for(fake, monkeypatch, deadline=9)
    runner(SOURCE, "python", "1\n")      # uses 3.0 s of the run's 9 s
    runner(SOURCE, "python", "2\n")      # 6.0 s used; 3.0 s left
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python", "3\n")
    assert fake.posts == 3                # the third started at exactly 3 s
    assert "deadline" in caught.value.reason
    assert not caught.value.retryable
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python", "4\n")
    assert fake.posts == 3


def test_no_submission_starts_without_enough_deadline(monkeypatch, clock):
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch, deadline=10)
    clock[0] += 8                         # 2 s left < MIN_SUBMIT_SECONDS
    with pytest.raises(j0.Judge0RunInterrupted, match="deadline"):
        runner(SOURCE, "python")
    assert fake.posts == 0 and runner.budget.used == 0


def test_the_submission_cap_fails_closed(monkeypatch, clock):
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch, budget=2)
    runner(SOURCE, "python", "1\n")
    runner(SOURCE, "python", "2\n")
    with pytest.raises(j0.Judge0RunInterrupted, match="budget exhausted"):
        runner(SOURCE, "python", "3\n")
    assert fake.posts == 2
    with pytest.raises(j0.Judge0RunInterrupted):
        runner(SOURCE, "python", "4\n")
    assert fake.posts == 2


@pytest.mark.parametrize("budget", [None, 0, -1, True, "10",
                                    j0.MAX_SUBMISSIONS_CEILING + 1])
def test_there_is_no_default_or_unlimited_budget(monkeypatch, budget):
    monkeypatch.setattr(j0, "_http", FakeJudge0())
    with pytest.raises(j0.Judge0RunRefused):
        j0.Judge0CertificationRunner("python", max_submissions=budget,
                                     config=ce_config())


@pytest.mark.parametrize("deadline", [0, -5, float("inf"), float("nan"),
                                      j0.MAX_DEADLINE_SECONDS + 1])
def test_the_deadline_is_bounded(monkeypatch, deadline):
    monkeypatch.setattr(j0, "_http", FakeJudge0())
    with pytest.raises(j0.Judge0RunRefused):
        j0.Judge0CertificationRunner("python", max_submissions=5,
                                     deadline_seconds=deadline,
                                     config=ce_config())


def test_a_runner_runs_one_language_only(monkeypatch, clock):
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunRefused):
        runner("class Main {}", "java")
    assert fake.calls == []


# ═════════════════════════════════════════════════════════════
# Sanitization: tokens, URLs, query strings, keys
# ═════════════════════════════════════════════════════════════

def test_tokens_urls_and_queries_never_reach_evidence_or_logs(
        monkeypatch, clock, caplog):
    leaky = (f"denied for https://{CE_HOST}/submissions/"
             f"00000001-1111-4222-8333-444455556666?base64_encoded=true"
             f"&rapidapi-key={KEY}ABCDEFGHIJKLMNOPQRSTUVWXYZ "
             f"token=ZZZZYYYYXXXXWWWWVVVVUUUUTTTT")
    fake = FakeJudge0(pending=0)
    runner = runner_for(fake, monkeypatch)
    ok = runner(SOURCE, "python", "1\n")
    fake.on_poll = lambda token, k: Resp(None, 403, leaky)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(j0.Judge0RunInterrupted) as caught:
        runner(SOURCE, "python", "2\n")

    surfaces = [str(caught.value), caught.value.reason, repr(ok),
                repr(runner.ledger), caplog.text]
    for text in surfaces:
        assert "1111-4222-8333" not in text
        assert "base64_encoded=true" not in text
        assert KEY not in text
        assert "ZZZZYYYYXXXX" not in text
        assert f"https://{CE_HOST}" not in text
    assert all(entry["token_sha256"] in ("",) or
               re.fullmatch(r"[0-9a-f]{16}", entry["token_sha256"])
               for entry in runner.ledger)


def test_strict_verdicts_sanitize_the_status_description(monkeypatch,
                                                         clock):
    fake = FakeJudge0(executor=executor_with(
        11, "", description=f"Runtime Error https://{CE_HOST}/x?y=z"))
    runner = runner_for(fake, monkeypatch)
    verdict = runner(SOURCE, "python")
    assert CE_HOST not in verdict["status"] and "?y=z" not in verdict["status"]


# ═════════════════════════════════════════════════════════════
# Host: one source of truth, CE only
# ═════════════════════════════════════════════════════════════

def test_the_host_has_one_source_of_truth_and_it_is_judge0_ce():
    from django.conf import settings

    assert execution_config.DEFAULT_JUDGE0_HOST == "judge0-ce.p.rapidapi.com"
    assert j0.CERTIFIABLE_RAPIDAPI_HOSTS == {
        execution_config.DEFAULT_JUDGE0_HOST}
    assert execution_config.judge0_config({}).host == \
        execution_config.DEFAULT_JUDGE0_HOST
    assert not hasattr(settings, "JUDGE0_API_HOST")
    env_example = pathlib.Path(__file__).resolve().parents[1] / ".env.example"
    hosts = [line.split("=", 1)[1].strip()
             for line in env_example.read_text("utf-8").splitlines()
             if line.startswith("JUDGE0_API_HOST=")]
    assert hosts == [execution_config.DEFAULT_JUDGE0_HOST]


@pytest.mark.parametrize("env,match", [
    ({"JUDGE0_API_HOST": "judge0-extra-ce.p.rapidapi.com"}, "Extra CE"),
    ({"JUDGE0_URL": "https://judge0-extra-ce.p.rapidapi.com",
      "JUDGE0_API_HOST": "judge0-extra-ce.p.rapidapi.com"}, "403"),
    ({"JUDGE0_URL": "https://evil.p.rapidapi.com"}, "not the configured"),
    ({"JUDGE0_URL": f"http://{CE_HOST}"}, "https"),
    ({"JUDGE0_API_KEY": ""}, "JUDGE0_API_KEY"),
])
def test_a_host_that_may_not_be_certified_is_refused_before_any_request(
        monkeypatch, env, match):
    fake = FakeJudge0()
    monkeypatch.setattr(j0, "_http", fake)
    with pytest.raises(j0.Judge0RunRefused, match=match):
        j0.Judge0CertificationRunner("python", max_submissions=5,
                                     config=ce_config(**env))
    assert fake.calls == []


def test_the_default_and_self_hosted_configurations_are_allowed():
    assert j0.host_problems(ce_config()) == []
    assert j0.host_problems(ce_config(
        JUDGE0_URL="http://judge0.internal:2358", JUDGE0_API_KEY="")) == []


# ═════════════════════════════════════════════════════════════
# Runtime identity: exact match, limits within the provider's maxima
# ═════════════════════════════════════════════════════════════

def test_the_observed_identity_binds_host_id_runtime_and_limits(
        monkeypatch, clock):
    fake = FakeJudge0()
    runner = runner_for(fake, monkeypatch)
    spec, config_info = runner.observe()
    assert fake.count("GET", "metadata") == j0.METADATA_REQUESTS
    assert fake.posts == 0
    assert (spec.provider, spec.provider_host, spec.language_id,
            spec.runtime_name) == ("judge0-rapidapi", CE_HOST, 92,
                                   "Python (3.11.2)")
    assert spec.policy_match
    assert spec.limits["cpu_time_limit"] == {"value": 5.0,
                                             "source": "EXPLICIT"}
    assert j0.identity_problems(spec, config_info, runner) == []


def test_an_unexpected_runtime_version_is_refused(monkeypatch, clock):
    fake = FakeJudge0(runtimes={92: "Python (3.12.5)"})
    runner = runner_for(fake, monkeypatch)
    spec, config_info = runner.observe()
    problems = j0.identity_problems(spec, config_info, runner)
    assert any("runtime mismatch" in p and "3.12.5" in p and "3.11.2" in p
               for p in problems)


@pytest.mark.parametrize("config_info,match", [
    ({"max_cpu_time_limit": 2.0, "max_memory_limit": 512000}, "exceeds"),
    ({"max_memory_limit": 512000}, "does not report"),
])
def test_limits_outside_the_providers_maxima_are_refused(
        monkeypatch, clock, config_info, match):
    fake = FakeJudge0(config_info=config_info)
    runner = runner_for(fake, monkeypatch)
    spec, info = runner.observe()
    assert any(match in p for p in j0.identity_problems(spec, info, runner))


def test_unusable_metadata_is_refused_and_sanitized(monkeypatch, clock):
    fake = FakeJudge0(runtimes={})
    runner = runner_for(fake, monkeypatch)
    with pytest.raises(j0.Judge0RunRefused) as caught:
        runner.observe()
    assert f"https://{CE_HOST}" not in str(caught.value)


# ═════════════════════════════════════════════════════════════
# Parity with the learner grader, and the provider adapter
# ═════════════════════════════════════════════════════════════

def test_poll_bounds_equal_the_learner_graders():
    from groups import coding_views

    assert j0.POLL_MAX_ATTEMPTS == coding_views.POLL_MAX_ATTEMPTS
    assert j0.POLL_INTERVAL_SECONDS == coding_views.POLL_INTERVAL_SECONDS
    assert j0.POST_TIMEOUT_SECONDS == coding_views.POST_TIMEOUT_SECONDS
    assert j0.POLL_REQUEST_TIMEOUT_SECONDS == \
        coding_views.POLL_REQUEST_TIMEOUT_SECONDS
    assert j0.MIN_SUBMIT_SECONDS == coding_views.MIN_SUBMIT_SECONDS


def test_the_poller_never_posts(monkeypatch, clock):
    fake = FakeJudge0(pending=3)
    provider = Judge0Provider(ce_config(), sleep=j0._sleep, http=fake)
    token, verdict = provider.create_submission(SOURCE, 92, "", limits={},
                                                timeout=5)
    assert verdict is None
    provider.poll_submission(token, attempts=10, interval=0.5,
                             deadline=grading_deadline.Deadline(60),
                             request_timeout=5)
    assert fake.posts == 1
    assert provider.request_counts == {"metadata": 0, "submit": 1,
                                       "poll": 4}


@pytest.mark.parametrize("bad", ["wait", "expected_output"])
def test_the_payload_refuses_anything_but_limits(bad):
    provider = Judge0Provider(ce_config(), http=FakeJudge0())
    with pytest.raises(ValueError):
        provider.create_submission(SOURCE, 92, "", limits={bad: True},
                                   timeout=5)


def test_the_provider_halves_sanitize_their_own_error_text():
    """Defence in depth: `create_submission`/`poll_submission` return
    sanitized provider text even to a caller other than the runner."""
    leaky = (f"denied https://{CE_HOST}/submissions/abc?base64_encoded=true"
             f" ZZZZYYYYXXXXWWWWVVVVUUUUTTTT")
    fake = FakeJudge0()
    fake.on_post = lambda n, payload: Resp(None, 403, leaky)
    provider = Judge0Provider(ce_config(), http=fake)
    token, verdict = provider.create_submission(SOURCE, 92, "", timeout=5)
    assert token is None
    for key in ("error", "judge0_detail"):
        assert f"https://{CE_HOST}" not in verdict[key]
        assert "base64_encoded" not in verdict[key]
        assert "ZZZZYYYYXXXX" not in verdict[key]
