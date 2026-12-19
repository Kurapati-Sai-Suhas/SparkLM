"""
QP-G95 (Agent C) -- GR-160: a human-authored per-question wrapper
(`Question.hidden_wrapper_code`) never reaches a learner execution.

QP-G94 (`test_qpg94_wrapper_invariant.py`) proved that the GENERATED harnesses
carry no hidden stdin, expected output or reference. A custom wrapper is
arbitrary text written by a person: it can hold hidden data in any encoding
(plain, base64, reversed, split, character codes, hex), and a learner's Run
program can print its own file (review D-04). No scan can prove such text
clean, so the guarantee here is NOT a scan: learner execution (Run, Submit,
the agent's grade_submission) accepts a custom wrapper only when it is
byte-identical to a generated template for that language, and refuses every
other one BEFORE any provider call, with a learner-safe body.

Every execution goes through the REAL `_run_on_judge0` against the in-process
`FakeJudge0`; the `requests` module itself is a tripwire. The fake "learner
program" prints base64 of its own source -- the D-04 attack -- so anything a
wrapper carried would come back in the Run response if it ever executed.
"""

import base64
import json
import logging
import types

import pytest
import requests
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

import groups.coding_views as coding_views
from common import languages
from groups import execution_contract, grading_deadline, services
from groups.agent import tools as toolkit
from groups.models import (
    CodeSubmission, CodingPortal, ExecutionFailure, Question,
    SubmissionIdempotencyKey, Topic, UserCodingProfile,
)
from groups.services import GradingService
from groups.test_qpg91_judge0_fake import FakeJudge0

User = get_user_model()

HIDDEN_STDIN = "ZQ95_HIDDEN_STDIN_5531"
HIDDEN_EXPECTED = "ZQ95_HIDDEN_EXPECTED_8820"
REFERENCE_MARK = "ZQ95_REFERENCE_BODY_6047"
SECRETS = (HIDDEN_STDIN, HIDDEN_EXPECTED, REFERENCE_MARK)

LANGS = ("python", "javascript", "java", "c", "cpp")

STARTERS = {
    "python": "class Solution:\n    def shout(self, s: str) -> str:\n"
              "        return s\n",
    "javascript": "class Solution {\n  shout(s) { return s; }\n}\n",
    "java": "class Solution {\n  public String shout(String s) "
            "{ return s; }\n}\n",
    "c": "#include <stdio.h>\nint main(void) { puts(\"x\"); return 0; }\n",
    "cpp": "#include <iostream>\nint main() { std::cout << \"x\"; }\n",
}


def encodings(secret):
    """Every encoding the attack wrappers below use, and plain text."""
    raw = secret.encode()
    return {
        "plain": secret,
        "base64": base64.b64encode(raw).decode(),
        "reversed": secret[::-1],
        "hex": raw.hex(),
        "charcodes": ",".join(str(b) for b in raw),
        "charcodes_spaced": ", ".join(str(b) for b in raw),
    }


def _b64(text):
    return base64.b64encode(text.encode()).decode()


def _codes(text):
    return ", ".join(str(ord(c)) for c in text)


#: Wrappers an author could write. Each embeds hidden data (or the
#: reference) a different way; one embeds nothing at all. ALL are refused:
#: the decision does not depend on what the text contains.
ATTACK_WRAPPERS = {
    "direct_hidden_input": (
        f"_CASE = {HIDDEN_STDIN!r}\n{{user_code}}\n"
        "print(Solution().shout(input()))\n"),
    "direct_expected_output": (
        "{user_code}\n"
        f"print({HIDDEN_EXPECTED!r})\n"),
    "reference_solution": (
        "{user_code}\n"
        "class _Reference:\n"
        f"    def shout(self, s):  # {REFERENCE_MARK}\n"
        "        return s.upper()\n"
        "print(_Reference().shout(input()))\n"),
    "base64": (
        "import base64\n{user_code}\n"
        f"_K = base64.b64decode({_b64(HIDDEN_EXPECTED)!r}).decode()\n"
        "print(Solution().shout(input()))\n"),
    "reversed": (
        "{user_code}\n"
        f"_K = {HIDDEN_EXPECTED[::-1]!r}[::-1]\n"
        "print(Solution().shout(input()))\n"),
    "split": (
        "{user_code}\n"
        f"_K = {HIDDEN_STDIN[:6]!r} + {HIDDEN_STDIN[6:13]!r} + "
        f"{HIDDEN_STDIN[13:]!r}\n"
        "print(Solution().shout(input()))\n"),
    "char_codes": (
        "{user_code}\n"
        f"_K = ''.join(map(chr, [{_codes(HIDDEN_EXPECTED)}]))\n"
        "print(Solution().shout(input()))\n"),
    "hex": (
        "{user_code}\n"
        f"_K = bytes.fromhex({HIDDEN_STDIN.encode().hex()!r}).decode()\n"
        "print(Solution().shout(input()))\n"),
    "benign_no_secret_at_all": (
        "{user_code}\nprint(Solution().shout(input()))\n"),
}


# ═════════════════════════════════════════════════════════════
# Fixtures: a tripwire, the real runner against FakeJudge0
# ═════════════════════════════════════════════════════════════

@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached the real network layer")

    for name in ("get", "post", "put", "request"):
        monkeypatch.setattr(requests, name, refuse)
    monkeypatch.setattr(requests.Session, "request", refuse)


def echo_own_source(source, language, stdin):
    """The D-04 learner program: print base64 of its own file."""
    return {"status_id": 3, "status": "Accepted",
            "stdout": base64.b64encode(source.encode()).decode() + "\n",
            "stderr": "", "compile_output": ""}


def answers_correctly(source, language, stdin):
    """A correct program on every hidden case."""
    return {"status_id": 3, "status": "Accepted",
            "stdout": HIDDEN_EXPECTED + "\n", "stderr": "",
            "compile_output": ""}


@pytest.fixture
def judge0(monkeypatch):
    """
    FakeJudge0 behind the REAL `_run_on_judge0`. `coding_views.requests` is
    replaced by a namespace holding only the fake; the global `requests`
    stays a tripwire for every other module.
    """
    fake = FakeJudge0(host="127.0.0.1:9", scheme="http",
                      executor=echo_own_source, pending=1)
    monkeypatch.setattr(coding_views, "JUDGE0_BASE", fake.base)
    monkeypatch.setattr(coding_views, "requests", types.SimpleNamespace(
        post=fake.post, get=fake.get,
        RequestException=requests.RequestException,
        Timeout=requests.Timeout, HTTPError=requests.HTTPError))
    now = [1000.0]
    monkeypatch.setattr(grading_deadline, "_clock", lambda: now[0])
    monkeypatch.setattr(coding_views, "_poll_sleep",
                        lambda seconds: now.__setitem__(0, now[0] + seconds))
    return fake


@pytest.fixture
def user(db):
    u = User.objects.create_user(username="g95-c", password="G95#pass!c",
                                 email="g95-c@example.invalid")
    UserCodingProfile.objects.create(user=u, elo_rating=1200)
    return u


@pytest.fixture
def client(user):
    api = APIClient()
    api.force_authenticate(user=user)
    return api


def make_question(wrapper=None, contract="v1", pk=9560, topic_name="Array",
                  trusted=False):
    """`trusted`: PUBLISHED + ORACLE_VERIFIED, the only rows the agent offers.
    Created that way (an INSERT); the trusted-content trigger guards UPDATEs."""
    trust = ({"trust_state": Question.TRUST_ORACLE_VERIFIED,
              "verified_language": "python"} if trusted else {})
    portal = CodingPortal.objects.create(name=f"G95 C portal {pk}")
    topic, _ = Topic.objects.get_or_create(
        name=topic_name, defaults={"structure_type": "flat", "portal": portal})
    return Question.objects.create(
        id=pk, title="Shout", content="<p>Echo the string.</p>", topic=topic,
        base_difficulty=1200.0, boilerplate_code=dict(STARTERS),
        execution_contract_version=contract,
        # A JSON argument array, so every contract (v3's envelope included)
        # can bind it.
        hidden_test_cases=[{"stdin": json.dumps([HIDDEN_STDIN]),
                            "expected_output": HIDDEN_EXPECTED},
                           {"stdin": json.dumps([HIDDEN_STDIN + "2"]),
                            "expected_output": HIDDEN_EXPECTED}],
        hidden_wrapper_code=dict(wrapper or {}),
        status=Question.STATUS_PUBLISHED, **trust)


def starter(language):
    return STARTERS[languages.canonical(language) or language]


def run(client, question, language="python", code=None, stdin="abc"):
    return client.post(reverse("code-run"), {
        "code": code or starter(language), "language": language,
        "stdin": stdin, "problem_id": question.pk}, format="json")


def submit(client, question, language="python", code=None, key=None):
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": key}
    return client.post(reverse("code-submit"), {
        "problem_id": question.pk, "code": code or starter(language),
        "language": language}, format="json", **headers)


def offered(user, question):
    """An agent session that was offered `question` (the agent's own path)."""
    session = toolkit.Session(user=user)
    toolkit.get_candidate_problems(session)
    assert question.pk in session.offered_question_ids
    return session


def learner_observable(response):
    """The response body, plus base64-decoded program output where present."""
    text = json.dumps(response.data, default=str)
    stdout = (response.data or {}).get("stdout") \
        if isinstance(response.data, dict) else None
    if isinstance(stdout, str) and stdout.strip():
        try:
            text += base64.b64decode(stdout.strip()).decode("utf-8", "replace")
        except Exception:                                  # noqa: BLE001
            pass
    return text


def assert_no_secret(text, extra=()):
    for secret in SECRETS + tuple(extra):
        for kind, form in encodings(secret).items():
            assert form not in text, (secret, kind)


def assert_nothing_executed(fake):
    assert fake.posts == 0, "a refused custom wrapper reached the provider"
    assert fake.payloads == []


# ═════════════════════════════════════════════════════════════
# 1. Embedded hidden data never reaches a learner execution
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
@pytest.mark.parametrize("attack", sorted(ATTACK_WRAPPERS))
def test_run_refuses_every_custom_wrapper_before_execution(
        client, judge0, attack, caplog):
    wrapper = ATTACK_WRAPPERS[attack]
    question = make_question({"python": wrapper})

    with caplog.at_level(logging.DEBUG):
        response = run(client, question)

    assert response.status_code == 409, response.data
    assert response.data["detail"] == "language_not_available"
    assert response.data["reason"] == services.LEARNER_HARNESS_NOT_REVIEWED
    assert_nothing_executed(judge0)
    body = learner_observable(response)
    assert_no_secret(body)
    assert_no_secret(caplog.text)
    # Not the wrapper, any line of it, or its digest.
    for line in wrapper.splitlines():
        if len(line.strip()) > 8 and "{user_code}" not in line:
            assert line.strip() not in body
            assert line.strip() not in caplog.text
    assert services.wrapper_digest(wrapper) not in body
    assert not ExecutionFailure.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("attack", sorted(ATTACK_WRAPPERS))
def test_submit_refuses_every_custom_wrapper_and_records_nothing(
        client, user, judge0, attack, caplog):
    wrapper = ATTACK_WRAPPERS[attack]
    question = make_question({"python": wrapper})
    judge0.executor = answers_correctly

    with caplog.at_level(logging.DEBUG):
        response = submit(client, question, key="g95-c-key-" + attack[:20])

    assert response.status_code == 409, response.data
    assert response.data["detail"] == "language_not_available"
    assert response.data["reason"] == services.LEARNER_HARNESS_NOT_REVIEWED
    assert_nothing_executed(judge0)
    assert_no_secret(learner_observable(response))
    assert_no_secret(caplog.text)
    assert not CodeSubmission.objects.exists()
    assert not ExecutionFailure.objects.exists()
    # Refused before the idempotency key was claimed: nothing to free.
    assert not SubmissionIdempotencyKey.objects.exists()
    profile = UserCodingProfile.objects.get(user=user)
    assert (profile.elo_rating, profile.total_submissions) == (1200, 0)


@pytest.mark.django_db
@pytest.mark.parametrize("commit", [True, False])
@pytest.mark.parametrize("attack", ["direct_expected_output", "base64",
                                    "reference_solution"])
def test_the_agent_tool_refuses_a_custom_wrapper(user, attack, commit):
    question = make_question({"python": ATTACK_WRAPPERS[attack]},
                             trusted=True)
    session = offered(user, question)
    calls = []

    def runner(source, language, stdin=""):
        calls.append(source)
        return answers_correctly(source, language, stdin)

    with pytest.raises(toolkit.ToolError, match="cannot be graded") as raised:
        toolkit.grade_submission(session, question_id=question.pk,
                                 language="python", source=STARTERS["python"],
                                 commit=commit, runner=runner)
    assert calls == []
    assert not CodeSubmission.objects.exists()
    assert_no_secret(str(raised.value))


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGS)
def test_every_language_refuses_its_own_custom_wrapper(client, judge0,
                                                       language):
    wrapper = f"// {HIDDEN_EXPECTED}\n{{user_code}}\n"
    question = make_question({language: wrapper})

    for response in (run(client, question, language),
                     submit(client, question, language)):
        assert response.status_code == 409, (language, response.data)
        assert_no_secret(learner_observable(response))
    assert_nothing_executed(judge0)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("stored_key,requested", [
    ("js", "javascript"), ("js", "js"), ("javascript", "js"),
    ("cpp", "c++"), ("c++", "cpp")])
def test_every_spelling_of_a_language_is_refused(client, judge0, stored_key,
                                                 requested):
    if requested not in coding_views.LANGUAGE_IDS:
        pytest.skip(f"{requested} is not an accepted request spelling")
    wrapper = f"/* {HIDDEN_STDIN} */\n{{user_code}}\n"
    question = make_question({stored_key: wrapper})
    if services.wrapper_for(question, requested) is None:
        pytest.skip(f"{stored_key!r} is not a registered spelling of "
                    f"{requested!r}")

    assert run(client, question, requested).status_code == 409
    assert submit(client, question, requested).status_code == 409
    assert_nothing_executed(judge0)


@pytest.mark.django_db
def test_grade_itself_refuses_without_calling_the_runner():
    """The guarantee holds in the service, not only in the views' pre-checks."""
    question = make_question({"python": ATTACK_WRAPPERS["base64"]})
    calls = []

    with pytest.raises(services.CustomWrapperRefused) as raised:
        GradingService(runner=lambda *a, **k: calls.append(a)).grade(
            question, "python", STARTERS["python"])
    assert calls == []
    assert isinstance(raised.value, services.ExecutionContractError)
    assert_no_secret(raised.value.details)
    assert ATTACK_WRAPPERS["base64"] not in raised.value.details


# ═════════════════════════════════════════════════════════════
# 2. The decision is identity with a generated template, not a scan
# ═════════════════════════════════════════════════════════════

GENERATED = {
    "python": services.GENERIC_PYTHON_WRAPPER,
    "javascript": services.GENERIC_JS_WRAPPER,
    "java": services.GENERIC_JAVA_WRAPPER,
}


@pytest.mark.django_db
@pytest.mark.parametrize("language", sorted(GENERATED))
def test_a_wrapper_equal_to_the_generated_template_is_served(client, judge0,
                                                             language):
    question = make_question({language: GENERATED[language]})

    response = run(client, question, language)
    assert response.status_code == 200, response.data
    assert judge0.posts == 1
    sent = base64.b64decode(judge0.payloads[0]["source_code"]).decode()
    assert sent == GradingService._build_executable(
        question, language, STARTERS[language].strip())[0]
    assert_no_secret(learner_observable(response))

    judge0.executor = answers_correctly
    response = submit(client, question, language)
    assert response.status_code == 200, response.data
    assert response.data["status"] == "accepted"
    assert_no_secret(learner_observable(response))


@pytest.mark.django_db
@pytest.mark.parametrize("variant", [
    lambda t: t + "\n", lambda t: t.replace("\n", "\r\n"),
    lambda t: " " + t, lambda t: t.replace("import sys", "import  sys", 1),
    lambda t: t + f"# {HIDDEN_EXPECTED}\n"],
    ids=["trailing_newline", "crlf", "leading_space", "inner_edit",
         "appended_secret"])
def test_a_near_copy_of_the_generated_template_is_refused(client, judge0,
                                                          variant):
    question = make_question(
        {"python": variant(services.GENERIC_PYTHON_WRAPPER)})
    assert run(client, question).status_code == 409
    assert submit(client, question).status_code == 409
    assert_nothing_executed(judge0)


@pytest.mark.django_db
def test_a_template_of_another_language_is_not_accepted(client, judge0):
    question = make_question({"java": services.GENERIC_PYTHON_WRAPPER})
    assert run(client, question, "java").status_code == 409
    assert_nothing_executed(judge0)


def test_the_allow_list_is_derived_from_the_generator_constants():
    for language, template in GENERATED.items():
        assert services.generated_wrapper_digests(language) == frozenset(
            {services.wrapper_digest(template)})
    # C and C++ have no legacy generated wrapper: the learner's program is
    # self-contained under the legacy path, and the 2026-10-14 function
    # binding is served only through the canonical generated harness.
    assert services.generated_wrapper_digests("c") == frozenset()
    assert services.generated_wrapper_digests("cpp") == frozenset()


# ═════════════════════════════════════════════════════════════
# 3. Everything legitimate still works
# ═════════════════════════════════════════════════════════════

CONTRACT_MATRIX = [(c, lang) for c in ("v1", "v2", "v3") for lang in LANGS
                   if not (c == "v3" and lang != "python")]


@pytest.mark.django_db
@pytest.mark.parametrize("contract,language", CONTRACT_MATRIX)
def test_every_supported_contract_still_runs_and_grades(client, judge0,
                                                        contract, language):
    question = make_question(contract=contract)

    response = run(client, question, language, stdin='"abc"')
    assert response.status_code == 200, (contract, language, response.data)
    # The D-04 echo of the whole executable carries nothing hidden (GR-128,
    # end to end through the real view and runner).
    assert_no_secret(learner_observable(response))

    judge0.executor = answers_correctly
    response = submit(client, question, language)
    assert response.status_code == 200, (contract, language, response.data)
    assert response.data["status"] == "accepted"
    assert_no_secret(learner_observable(response))
    assert CodeSubmission.objects.count() == 1


@pytest.mark.django_db
def test_another_language_of_the_same_question_is_unaffected(client, judge0):
    question = make_question({"python": ATTACK_WRAPPERS["base64"]})

    assert submit(client, question, "python").status_code == 409
    assert judge0.posts == 0
    judge0.executor = answers_correctly
    response = submit(client, question, "java")
    assert response.status_code == 200, response.data
    sent = base64.b64decode(judge0.payloads[0]["source_code"]).decode()
    assert "public class Main" in sent and _b64(HIDDEN_EXPECTED) not in sent


@pytest.mark.django_db
@pytest.mark.parametrize("stored", [{}, {"python": "   "}, {"python": None},
                                    {"python": ""}])
def test_a_blank_wrapper_entry_is_no_wrapper(client, judge0, stored):
    question = make_question(stored)
    assert run(client, question).status_code == 200
    assert judge0.posts == 1


@pytest.mark.django_db
def test_authoring_internals_still_use_the_custom_wrapper():
    """Oracle, quality gate and identity digests are not learner execution:
    they keep building through the question's own wrapper."""
    wrapper = ATTACK_WRAPPERS["benign_no_secret_at_all"]
    question = make_question({"python": wrapper})

    executable, stored = GradingService._build_executable(
        question, "python", STARTERS["python"])
    assert executable == wrapper.replace("{user_code}", STARTERS["python"])
    assert stored == STARTERS["python"]
    plan = GradingService.quality_execution_plan(question)
    assert plan.build_executable(STARTERS["python"], "python") == executable


@pytest.mark.django_db
def test_the_learner_seam_is_the_one_every_learner_path_consults(
        client, user, judge0, monkeypatch):
    """A refusal from the ONE predicate stops Run, Submit and the agent,
    even for a question with no custom wrapper."""
    question = make_question(trusted=True)
    monkeypatch.setattr(services, "learner_wrapper_refusal",
                        lambda q, lang: services.LEARNER_HARNESS_NOT_REVIEWED)

    assert run(client, question).status_code == 409
    assert submit(client, question).status_code == 409
    session = offered(user, question)
    with pytest.raises(toolkit.ToolError, match="cannot be graded"):
        toolkit.grade_submission(session, question_id=question.pk,
                                 language="python", source=STARTERS["python"],
                                 commit=True,
                                 runner=lambda *a, **k: answers_correctly(
                                     *a, **k))
    assert_nothing_executed(judge0)
    assert not CodeSubmission.objects.exists()


@pytest.mark.django_db
def test_next_problem_reports_the_refused_language_as_blocked(client,
                                                              monkeypatch):
    from groups.hybrid_router import RoutingClassifier

    monkeypatch.setattr(RoutingClassifier, "predict_route",
                        lambda self, *a, **k: "flat")
    question = make_question({"python": ATTACK_WRAPPERS["base64"]})

    response = client.get(reverse("code-next-problem"), {"topic": "Array"})

    assert response.status_code == 200, response.data
    assert response.data["id"] == str(question.pk)
    offered = response.data["languages"]
    assert "python" not in offered["ready"]
    assert offered["blocked"]["python"] == services.LEARNER_HARNESS_MESSAGE
    body = json.dumps(response.data, default=str)
    assert _b64(HIDDEN_EXPECTED) not in body
    assert "base64.b64decode" not in body


# ═════════════════════════════════════════════════════════════
# 4. Diagnostics never disclose harness source or hidden data
# ═════════════════════════════════════════════════════════════

def quoting_compiler(source, language, stdin):
    """A compiler that quotes EVERY executable line, plus an encoded echo."""
    lines = [f"main.x:{n}: error near: {line}"
             for n, line in enumerate(source.splitlines(), 1)]
    return {"status_id": 6, "status": "Compilation Error", "stdout": "",
            "stderr": "\n".join(lines),
            "compile_output": "\n".join(lines) + "\n"
            + base64.b64encode(source.encode()).decode() + "\n"}


@pytest.mark.django_db
@pytest.mark.parametrize("language", LANGS)
def test_compile_errors_never_carry_hidden_data(client, judge0, language):
    question = make_question()
    judge0.executor = quoting_compiler

    response = run(client, question, language)
    assert response.status_code == 200, response.data
    body = json.dumps(response.data)
    assert_no_secret(body)
    for line in response.data["compile_output"].splitlines():
        try:
            decoded = base64.b64decode(line.strip(), validate=True).decode()
        except Exception:                                  # noqa: BLE001
            continue
        assert_no_secret(decoded)

    response = submit(client, question, language)
    assert response.status_code == 200, response.data
    assert response.data["status"] == "compile_error"
    assert not {"stderr", "compile_output", "stdout",
                "test_results"} & set(response.data)
    assert_no_secret(json.dumps(response.data, default=str))


def test_generated_templates_hold_no_question_data():
    """The allow-list is safe by construction: its members are module
    constants, built without any question, case or reference."""
    for template in GENERATED.values():
        assert_no_secret(template)
    for template in execution_contract.V2_WRAPPERS.values():
        assert_no_secret(template)
