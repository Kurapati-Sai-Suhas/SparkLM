"""
QP-G94 Agent C, task 4 (GR-149): caching canonical eligibility decisions,
required before any D6 activation. The flag stays OFF.

  * per-request memo: one decision per (version id + digest, language) per
    request / agent tool call;
  * optional process cache (`SPARKLM_ELIGIBILITY_CACHE_TTL`, OFF by
    default, capped) keyed by `trust_derivation.eligibility_fingerprint`;
  * every input change — activation, approval, promotion stamp, version,
    certification header, runtime observation, technical rejection,
    educational review, withdrawal (status), reference, policy — changes
    the key; a positive decision is never reused across a version change;
  * fail closed: no fingerprint -> bypass; a state that moved during the
    decision is not stored; predicate failures are not stored; entries
    expire at the TTL or when the runtime observation leaves the monitor
    window;
  * thread safety under concurrent decisions and state changes.
"""
import datetime
import random
import threading
import time
import types

import pytest
from django.utils import timezone

import groups.coding_views as coding_views
from groups import canonical_grading, canonical_serving, execution_identity
from groups import trust_derivation as td
from groups.models import Question, QuestionApproval, VersionActivation
from groups import test_qpg91_canonical_chain as chain
from groups import test_qpg91_serving_paths as paths
from groups.test_qpg90_canonical_lifecycle import (
    CASES, add_reference, record, spec_json,
)

people = paths.people
question = paths.question
canonical = paths.canonical
learner = paths.learner
client = paths.client

TTL = canonical_serving.CACHE_TTL_ENV
cache = canonical_serving.eligibility_cache


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


def counting_predicate(monkeypatch, eligible=("python",)):
    calls = []

    def fake(version, language, *, runtime_identity=None, using="default"):
        calls.append((version.pk, language))
        if language in eligible:
            return True, []
        return False, [td.Reason(td.NO_CERTIFICATION, "not certified")]

    monkeypatch.setattr(td, "canonical_language_eligibility", fake)
    return calls


def key(version, language="python"):
    return td.eligibility_fingerprint(version, language)[0]


def record_v2(question, people, tmp_path, **spec):
    """A second canonical version (the `canonical` fixture's sentinel
    legacy suite is cleared first: recording refuses a legacy suite)."""
    Question.objects.filter(pk=question.pk).update(hidden_test_cases=[])
    return record(question, people, tmp_path, name="v2",
                  spec=spec_json(**spec))


def new_header(version, people):
    """One more (FAIL, probe-less) certification header row."""
    import uuid

    from groups import certification, question_versions
    from groups.models import LanguageCertification, ReferenceSolution

    spec, _ = question_versions.spec_for(version)
    reference = ReferenceSolution.objects.filter(
        question_id=version.question_id, language="python").latest("pk")
    LanguageCertification.objects.create(
        version=version, language="python",
        runtime_identity=certification.standin_identity("python"),
        run_id=uuid.uuid4(), policy_version=td.CERT_POLICY_VERSION,
        reference=reference, reference_source_hash=reference.source_hash,
        evidence_digest="0" * 64, verdict="FAIL", blockers=["g94 C"],
        recorded_by=people["author"],
        **certification.current_digests(version, spec, "python", "default"))


# ═════════════════════════════════════════════════════════════
# Defaults: flag OFF, process cache OFF
# ═════════════════════════════════════════════════════════════

@pytest.mark.parametrize("value,expected", [
    (None, 0.0), ("", 0.0), ("0", 0.0), ("-5", 0.0), ("abc", 0.0),
    ("nan", 0.0), ("10", 10.0), ("3600", float(
        canonical_serving.MAX_TTL_SECONDS))])
def test_the_process_cache_is_off_unless_a_positive_ttl_is_set(
        monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(TTL, raising=False)
    else:
        monkeypatch.setenv(TTL, value)
    assert canonical_serving.cache_ttl_seconds() == expected


def test_the_serving_flag_is_off_by_default(monkeypatch):
    monkeypatch.delenv(canonical_serving.ENV_FLAG, raising=False)
    assert canonical_serving.enabled() is False


@pytest.mark.django_db
def test_without_ttl_nothing_is_stored_and_every_call_decides(
        canonical, monkeypatch):
    _question, version = canonical
    monkeypatch.delenv(TTL, raising=False)
    calls = counting_predicate(monkeypatch)
    for _ in range(3):
        assert canonical_serving.language_eligibility(version, "python")[0]
    assert len(calls) == 3 and len(cache) == 0


# ═════════════════════════════════════════════════════════════
# Per-request memo
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_request_memo_decides_once_per_language(canonical, monkeypatch):
    question, version = canonical
    paths.flag(monkeypatch)
    monkeypatch.delenv(TTL, raising=False)
    calls = counting_predicate(monkeypatch)
    with canonical_serving.request_scope():
        for _ in range(4):
            coding_views._servable_questions().count()
            canonical_serving.serving_for(question)
        with canonical_serving.request_scope():          # nested: shared
            canonical_serving.serving_for(question)
    assert sorted(calls) == sorted(set(calls))
    assert {language for _pk, language in calls} <= set(
        ("python", "javascript", "java", "c", "cpp"))
    # Outside the scope, nothing is remembered.
    before = len(calls)
    canonical_serving.serving_for(question)
    assert len(calls) > before
    assert len(cache) == 0


@pytest.mark.django_db
def test_a_request_decides_each_language_once(canonical, client,
                                              monkeypatch):
    question, version = canonical
    paths.flag(monkeypatch)
    monkeypatch.delenv(TTL, raising=False)
    calls = counting_predicate(monkeypatch)
    response = paths.next_problem(client, question)
    assert response.status_code == 200 and response.data["id"] == str(
        question.pk)
    assert len(calls) == len(set(calls)), calls


@pytest.mark.django_db
def test_the_memo_never_crosses_a_version(canonical, monkeypatch, people,
                                          tmp_path):
    question, version = canonical
    calls = counting_predicate(monkeypatch)
    v2 = record_v2(question, people, tmp_path, narrative="reworded")
    with canonical_serving.request_scope():
        canonical_serving.language_eligibility(version, "python")
        canonical_serving.language_eligibility(v2, "python")
        canonical_serving.language_eligibility(version, "python")
    assert calls == [(version.pk, "python"), (v2.pk, "python")]


def test_memos_are_per_thread():
    seen = {}

    def worker(name):
        with canonical_serving.request_scope():
            seen[name] = id(canonical_serving._REQUEST_MEMO.get())
            time.sleep(0.02)

    threads = [threading.Thread(target=worker, args=(n,)) for n in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert seen["a"] != seen["b"]
    assert canonical_serving._REQUEST_MEMO.get() is None


# ═════════════════════════════════════════════════════════════
# Process cache: hits, and invalidation by every input
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_the_process_cache_hits_until_an_input_changes(canonical,
                                                       monkeypatch, people):
    question, version = canonical
    monkeypatch.setenv(TTL, "30")
    calls = counting_predicate(monkeypatch)
    assert canonical_serving.language_eligibility(version, "python")[0]
    assert canonical_serving.language_eligibility(version, "python")[0]
    assert len(calls) == 1 and cache.stats["hits"] == 1
    # A returned reason list is a copy: mutating it changes no entry.
    _e, reasons, _c = canonical_serving.language_eligibility(version, "java")
    reasons.append("tampered")
    assert canonical_serving.language_eligibility(version, "java")[1] == [
        "not certified"]
    # A new activation row (same version) changes the key: re-decided.
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="again")
    canonical_serving.language_eligibility(version, "python")
    assert calls.count((version.pk, "python")) == 2


@pytest.mark.django_db
def test_every_input_changes_the_fingerprint(question, people, tmp_path,
                                             django_user_model,
                                             monkeypatch):
    """One chain; each change of an input the decision depends on gives a
    new key — and the key is stable when nothing changes."""
    chain.pending(question)
    version, reference, run, review, digest = chain.reviewed(
        question, people, tmp_path)
    seen = [key(version)]
    assert key(version) == seen[0]                       # stable

    def changed(label):
        current = key(version)
        assert current not in seen, label
        seen.append(current)

    chain.approve(version, people, run, review, digest)
    changed("approval")
    VersionActivation.objects.create(question=question, version=version,
                                     activated_by=people["approver"],
                                     reason="g94 C fingerprint")
    changed("activation")
    QuestionApproval.objects.filter(question_version=version).update(
        promoted_at=timezone.now(), promoted_by=people["approver"])
    changed("promotion stamp")
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_PUBLISHED)
    changed("publication")
    Question.objects.filter(pk=question.pk).update(
        status=Question.STATUS_DRAFT)
    changed("withdrawal")
    other = django_user_model.objects.create_user(
        username="g94c-cache-second", password="pw", is_staff=True)
    chain.record_review(version, dict(people, second=other), run, digest,
                        who="second", decision="reject",
                        findings="case c02 is redundant")
    changed("technical rejection")
    chain.educate(version, people, decision="revise", who="author",
                  notes="say what an empty list returns")
    changed("educational review")
    new_header(version, people)
    changed("certification header")
    add_reference(question, people, "javascript")
    changed("reference")
    fake_obs = types.SimpleNamespace(
        pk=987654, identity_id=4321,
        observed_at=timezone.now())
    monkeypatch.setattr(execution_identity, "latest_observation",
                        lambda language, using=None: fake_obs)
    changed("runtime observation")
    monkeypatch.setattr(canonical_grading, "grader_digest",
                        lambda: "c" * 64)
    changed("grader (trust-policy identity)")
    monkeypatch.setattr(td, "CERT_POLICY_VERSION", "cert-policy-2")
    changed("certification policy")
    record(question, people, tmp_path, name="v2",
           spec=spec_json(cases=CASES + [([4, 4], 4, 2)]))
    changed("a newer version")
    # Another language is another key.
    assert key(version, "javascript") not in seen


@pytest.mark.django_db
def test_a_positive_decision_is_never_reused_across_a_version_change(
        canonical, monkeypatch, people, tmp_path):
    question, version = canonical
    monkeypatch.setenv(TTL, "30")
    calls = counting_predicate(monkeypatch)
    assert canonical_serving.language_eligibility(version, "python")[0]
    v2 = record_v2(question, people, tmp_path, narrative="reworded")
    VersionActivation.objects.create(question=question, version=v2,
                                     activated_by=people["approver"],
                                     reason="v2 current")
    monkeypatch.setattr(
        td, "canonical_language_eligibility",
        lambda v, lang, **k: (False, [td.Reason(td.NOT_CURRENT, "old")]))
    eligible, _r, code = canonical_serving.language_eligibility(version,
                                                                "python")
    assert eligible is False
    assert code == canonical_serving.QUESTION_NOT_ELIGIBLE
    assert len(calls) == 1


# ═════════════════════════════════════════════════════════════
# Fail closed
# ═════════════════════════════════════════════════════════════

@pytest.mark.django_db
def test_no_fingerprint_bypasses_the_cache(canonical, monkeypatch):
    _question, version = canonical
    monkeypatch.setenv(TTL, "30")
    calls = counting_predicate(monkeypatch)

    def broken(*_a, **_k):
        raise RuntimeError("postgres://user:secret@host/db")

    monkeypatch.setattr(td, "eligibility_fingerprint", broken)
    for _ in range(2):
        canonical_serving.language_eligibility(version, "python")
    assert len(calls) == 2 and len(cache) == 0
    assert cache.stats["bypassed"] == 2


@pytest.mark.django_db
def test_a_state_that_moved_during_the_decision_is_not_stored(
        canonical, monkeypatch):
    _question, version = canonical
    monkeypatch.setenv(TTL, "30")
    counting_predicate(monkeypatch)
    ticks = iter(range(100))
    monkeypatch.setattr(td, "eligibility_fingerprint",
                        lambda *a, **k: (("state", next(ticks)), None))
    canonical_serving.language_eligibility(version, "python")
    assert len(cache) == 0 and cache.stats["unstable"] == 1


@pytest.mark.django_db
def test_a_predicate_failure_is_never_cached(canonical, monkeypatch):
    _question, version = canonical
    monkeypatch.setenv(TTL, "30")

    def boom(*_a, **_k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(td, "canonical_language_eligibility", boom)
    eligible, _r, code = canonical_serving.language_eligibility(version,
                                                                "python")
    assert eligible is False
    assert code == canonical_serving.PREDICATE_UNAVAILABLE
    assert len(cache) == 0


@pytest.mark.django_db
def test_entries_expire_with_the_ttl_and_the_monitor_window(canonical,
                                                            monkeypatch):
    _question, version = canonical
    monkeypatch.setenv(TTL, "30")
    calls = counting_predicate(monkeypatch)
    start = timezone.now()
    clock = {"now": start}
    monkeypatch.setattr(timezone, "now", lambda: clock["now"])
    # The runtime observation leaves the monitor window in 5 s.
    monkeypatch.setattr(td, "eligibility_fingerprint",
                        lambda *a, **k: (("k",), start
                                         + datetime.timedelta(seconds=5)))
    canonical_serving.language_eligibility(version, "python")
    canonical_serving.language_eligibility(version, "python")
    assert len(calls) == 1
    clock["now"] = start + datetime.timedelta(seconds=6)
    canonical_serving.language_eligibility(version, "python")
    assert len(calls) == 2
    # Already outside the window: never stored.
    cache.clear()
    clock["now"] = start + datetime.timedelta(seconds=10)
    canonical_serving.language_eligibility(version, "python")
    assert len(cache) == 0
    # TTL bound without an observation (a negative cannot turn positive by
    # time alone, but entries still age out).
    monkeypatch.setattr(td, "eligibility_fingerprint",
                        lambda *a, **k: (("k2",), None))
    canonical_serving.language_eligibility(version, "python")
    assert len(cache) == 1
    clock["now"] = clock["now"] + datetime.timedelta(seconds=31)
    before = len(calls)
    canonical_serving.language_eligibility(version, "python")
    assert len(calls) == before + 1


# ═════════════════════════════════════════════════════════════
# Concurrency (no database: stubbed fingerprint and predicate)
# ═════════════════════════════════════════════════════════════

def test_concurrent_decisions_never_store_a_result_for_another_state(
        monkeypatch):
    """Readers decide while a writer flips the state. The decision for
    state s is "eligible iff s is even". Every stored entry must agree with
    the state its key names; no thread may raise."""
    monkeypatch.setenv(TTL, "30")
    state = {"s": 0}
    lock = threading.Lock()

    def fingerprint(version, language, using="default"):
        with lock:
            return (("s", state["s"], version.pk, language), None)

    def predicate(version, language, *, runtime_identity=None,
                  using="default"):
        with lock:
            s = state["s"]
        time.sleep(random.random() / 2000)
        if s % 2 == 0:
            return True, []
        return False, [td.Reason(td.STALE_CERTIFICATION, f"state {s}")]

    monkeypatch.setattr(td, "eligibility_fingerprint", fingerprint)
    monkeypatch.setattr(td, "canonical_language_eligibility", predicate)
    version = types.SimpleNamespace(pk=1, digest="d" * 64)
    errors, stop = [], threading.Event()

    def reader():
        try:
            while not stop.is_set():
                eligible, reasons, code = \
                    canonical_serving.language_eligibility(version, "python")
                assert (eligible and not reasons and code is None) or (
                    not eligible and code ==
                    canonical_serving.CERTIFICATION_STALE)
        except Exception as exc:                         # noqa: BLE001
            errors.append(exc)

    def writer():
        for _ in range(200):
            with lock:
                state["s"] += 1
            time.sleep(0.0005)
        stop.set()

    threads = [threading.Thread(target=reader) for _ in range(8)]
    threads.append(threading.Thread(target=writer))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors, errors[:3]
    with cache._lock:
        entries = dict(cache._entries)
    assert entries, "nothing was ever cached"
    for (_tag, s, _pk, _lang), (_expires, result) in entries.items():
        assert result[0] is (s % 2 == 0), (s, result)
    assert cache.stats["unstable"] >= 0


def test_the_cache_is_bounded(monkeypatch):
    monkeypatch.setenv(TTL, "30")
    monkeypatch.setattr(canonical_serving, "MAX_ENTRIES", 16)
    counter = iter(range(10_000))
    monkeypatch.setattr(td, "eligibility_fingerprint",
                        lambda *a, **k: (("n", next(counter) // 2), None))
    monkeypatch.setattr(td, "canonical_language_eligibility",
                        lambda *a, **k: (True, []))
    version = types.SimpleNamespace(pk=1, digest="d")
    for _ in range(100):
        canonical_serving.language_eligibility(version, "python")
    assert len(cache) <= 16
