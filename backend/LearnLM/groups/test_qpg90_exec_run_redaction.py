"""
QP-G90 (Agent B) — GR-122: Run never returns hidden wrapper source.

Run executes the learner's code INSIDE the question's harness. A compiler or
interpreter quotes source lines in its diagnostics, so a per-question hidden
wrapper's own lines could reach the learner through `stderr` or
`compile_output`. The response keeps the learner-useful part (the error, the
learner's own lines, line numbers) but never a harness-only line, an internal
path, a provider token, or provider metadata — and nothing is logged that
carries them either.

The stub runner builds realistic diagnostics FROM THE EXECUTABLE IT RECEIVES,
so the test fails if any wrapper line is echoed back.
"""

import json
import logging

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from groups import services
from groups.models import CodingPortal, Question, Topic

User = get_user_model()

SENTINEL = "ZQX_HIDDEN_WRAPPER_SENTINEL_7731"
LEARNER_MARK = "LEARNER_OWN_LINE_MARK"
TOKEN = "d85cd024-1548-4165-96c7-7bc88673f194"

WRAPPER = (
    "import sys\n"
    f"_GUARD = '{SENTINEL}'  # per-question harness detail\n"
    "{user_code}\n"
    f"print(Solution().solve(int(sys.stdin.read())))  # {SENTINEL}\n"
)

LEARNER_CODE = (
    "class Solution:\n"
    "    def solve(self, x):\n"
    f"        return [][x]  # {LEARNER_MARK}\n"
)


def traceback_runner(field, status_id):
    """Echo EVERY executable line, as an interpreter traceback would."""
    seen = {}

    def runner(source_code, language, stdin=""):
        seen["source"] = source_code
        lines = []
        for number, line in enumerate(source_code.splitlines(), start=1):
            lines.append(f'  File "/box/script.py", line {number}, in <module>')
            lines.append(f"    {line.strip()}")
        lines.append("IndexError: list index out of range")
        lines.append(f"token {TOKEN} at /usr/local/lib/python3.11/runpy.py")
        verdict = {"status_id": status_id, "status": "x", "stdout": "",
                   "stderr": "", "compile_output": "",
                   "time": "0.01", "memory": 900, "token": TOKEN,
                   "result_mode": "poll", "message": "Exited with error",
                   "exit_code": 1, "wall_time": "0.2"}
        verdict[field] = "Traceback (most recent call last):\n" + \
            "\n".join(lines) + "\n"
        return verdict
    runner.seen = seen
    return runner


@pytest.fixture
def user(db):
    return User.objects.create_user(username="g90-run", password="G90#pass!x",
                                    email="g90-run@example.invalid")


@pytest.fixture
def question(db):
    portal = CodingPortal.objects.create(name="G90 Run Portal")
    topic, _ = Topic.objects.get_or_create(
        name="G90RunTopic", defaults={"structure_type": "flat",
                                      "portal": portal})
    return Question.objects.create(
        id=9122, title="Echo", content="Return the input.", topic=topic,
        base_difficulty=1200.0,
        hidden_test_cases=[{"stdin": "1", "expected_output": "1"}],
        hidden_wrapper_code={"python": WRAPPER})


def run(user, question, runner, monkeypatch, caplog):
    # GR-160 (QP-G95): a custom wrapper that is not a generated template is
    # refused for learners before execution (test_qpg95_custom_wrappers.py).
    # GR-122's redaction is the layer BEHIND that refusal, so it is exercised
    # here as if this wrapper had been accepted.
    monkeypatch.setattr(services, "learner_wrapper_refusal",
                        lambda question, language: None)
    monkeypatch.setattr(coding_views, "_run_on_judge0", runner)
    client = APIClient()
    client.force_authenticate(user=user)
    with caplog.at_level(logging.DEBUG):
        return client.post(reverse("code-run"), {
            "code": LEARNER_CODE, "language": "python", "stdin": "3",
            "problem_id": question.id}, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize("field,status_id", [("stderr", 11),
                                             ("compile_output", 6),
                                             ("stdout", 3)])
def test_the_hidden_wrapper_never_reaches_the_response_or_the_logs(
        user, question, monkeypatch, caplog, field, status_id):
    runner = traceback_runner(field, status_id)

    response = run(user, question, runner, monkeypatch, caplog)

    assert response.status_code == 200, response.data
    # The stub really did receive the wrapped program.
    assert SENTINEL in runner.seen["source"]
    body = json.dumps(response.data)
    assert SENTINEL not in body
    assert SENTINEL not in caplog.text


@pytest.mark.django_db
def test_learner_useful_diagnostics_survive(user, question, monkeypatch,
                                            caplog):
    response = run(user, question, traceback_runner("stderr", 11),
                   monkeypatch, caplog)

    stderr = response.data["stderr"]
    assert "IndexError: list index out of range" in stderr
    assert LEARNER_MARK in stderr                  # the learner's own line
    assert "line 4" in stderr                      # line numbers kept
    assert "class Solution:" in stderr


@pytest.mark.django_db
def test_internal_paths_tokens_and_provider_metadata_are_not_returned(
        user, question, monkeypatch, caplog):
    response = run(user, question, traceback_runner("stderr", 11),
                   monkeypatch, caplog)

    body = json.dumps(response.data)
    assert TOKEN not in body
    assert "/box/" not in body and "/usr/local/lib" not in body
    # Only the learner-facing result fields, never provider bookkeeping.
    assert set(response.data) <= {"status", "status_id", "stdout", "stderr",
                                  "compile_output", "time", "memory"}


@pytest.mark.django_db
def test_a_scratch_run_without_a_question_keeps_its_output(user,
                                                           monkeypatch):
    """No wrapper: the learner's own program, own output."""
    monkeypatch.setattr(
        coding_views, "_run_on_judge0",
        lambda source, language, stdin="": {
            "status_id": 3, "status": "Accepted",
            "stdout": "import sys\nprint(42)\n", "stderr": "warning: x",
            "compile_output": "", "time": "0.01", "memory": 1,
            "token": TOKEN})
    client = APIClient()
    client.force_authenticate(user=user)

    response = client.post(reverse("code-run"), {
        "code": "print('import sys')\nprint('print(42)')", "language": "python",
        "stdin": ""}, format="json")

    assert response.status_code == 200
    assert response.data["stdout"] == "import sys\nprint(42)\n"
    assert response.data["stderr"] == "warning: x"
    assert TOKEN not in json.dumps(response.data)
