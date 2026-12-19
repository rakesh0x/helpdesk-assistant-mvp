"""Answer cache and fail-fast rate limiting. No database needed: search and the LLM are faked."""
import uuid

import groq
import httpx
import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

import answer as answer_mod
import answer_cache
import classifier
import graph
import llm
import retrieval
import server
from config import get_settings

QUESTION = "How do I reset my VPN password?"
REPLY = "You reset it in the identity portal."


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Counts LLM calls; every policy question is answered in full from one fake chunk."""
    calls = {"classify": 0, "generate": 0, "outcome": "answered"}
    chunk = retrieval.Candidate(1, "doc", "vpn.md", "VPN", None, False, "Reset it in the portal.", rerank_score=0.9)

    def classify(query, history, keys):
        calls["classify"] += 1
        return classifier.Classification([classifier.POLICY_QUESTION])

    def generate(query, sources):
        calls["generate"] += 1
        partial = calls["outcome"] == "partial"
        return answer_mod.Answer(REPLY, [chunk.citation()], ["badge access"] if partial else [],
                                 sentences=[{"text": REPLY, "source_id": chunk.source_id}])

    monkeypatch.setattr(graph, "_graph", None)
    monkeypatch.setattr(graph, "list_policy_keys", lambda: [])
    monkeypatch.setattr(classifier, "classify", classify)
    monkeypatch.setattr(retrieval, "search_policy_docs", lambda q, threshold=None: retrieval.RetrievalResult(q, [chunk], [0.9]))
    monkeypatch.setattr(answer_mod, "generate", generate)
    return calls


def _ask(message, user="alice"):
    return graph.run_turn(uuid.uuid4().hex, user, message)


def test_key_ignores_case_punctuation_and_spacing():
    assert answer_cache.cache_key("  How do I reset my VPN password?? ") == answer_cache.cache_key("how do i reset my vpn password")
    assert answer_cache.cache_key("and laptops?") is None  # too short: depends on the conversation


def test_entries_expire_and_oldest_is_evicted(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "answer_cache_max_entries", 2)
    for n in ("one", "two", "three"):
        answer_cache.put(f"question number {n}", {"reply": n})
    assert answer_cache.get("question number one") is None
    assert answer_cache.get("question number three") == {"reply": "three"}
    monkeypatch.setattr(settings, "answer_cache_ttl_s", -1.0)
    assert answer_cache.get("question number three") is None


def test_repeated_question_skips_the_llm(fake_pipeline):
    first = _ask(QUESTION)
    second = _ask("how do i reset my vpn password", user="bob")  # other user, other thread
    assert fake_pipeline == {"classify": 1, "generate": 1, "outcome": "answered"}
    assert second["reply"] == first["reply"] == REPLY
    assert second["citations"] == first["citations"] and second["outcome"] == "answered"
    assert second["status"] == "completed" and second["intents"] == [classifier.POLICY_QUESTION]


def test_cached_turn_is_recorded_in_the_conversation(fake_pipeline):
    _ask(QUESTION)
    thread = uuid.uuid4().hex
    graph.run_turn(thread, "alice", QUESTION)
    messages = graph.get_graph().get_state(graph._config(thread)).values["messages"]
    assert messages == [{"role": "user", "content": QUESTION}, {"role": "assistant", "content": REPLY}]


def test_partial_answers_and_personal_data_are_not_cached(fake_pipeline):
    fake_pipeline["outcome"] = "partial"
    _ask(QUESTION)
    fake_pipeline["outcome"] = "answered"
    with_email = "How do I reset the VPN password for jane.doe@example.com?"
    _ask(with_email)
    _ask(with_email)
    assert fake_pipeline["generate"] == 3


def test_changing_sources_clears_the_cache(fake_pipeline, monkeypatch):
    import ingest

    _ask(QUESTION)
    monkeypatch.setattr(ingest, "get_conn", lambda: (_ for _ in ()).throw(ingest.DatabaseError("no db")))
    with pytest.raises(Exception):
        ingest.delete_document("some-doc")
    _ask(QUESTION)
    assert fake_pipeline["generate"] == 2


# --------------------------------------------------------------------------- rate limits

def _rate_limit(retry_after):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    headers = {} if retry_after is None else {"retry-after": str(retry_after)}
    return groq.RateLimitError("slow down", response=httpx.Response(429, request=request, headers=headers), body=None)


class Completions:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _install(monkeypatch, *outcomes):
    from types import SimpleNamespace

    completions = Completions(*outcomes)
    monkeypatch.setattr(llm, "get_client", lambda: SimpleNamespace(chat=SimpleNamespace(completions=completions)))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    return completions


def test_long_rate_limit_fails_at_once(monkeypatch):
    completions = _install(monkeypatch, _rate_limit(15))
    with pytest.raises(llm.RateLimited) as err:
        llm.structured("s", "u", answer_mod.AnswerOut, effort="low")
    assert completions.calls == 1 and err.value.retry_after_s == 15


def test_brief_rate_limit_is_retried_once(monkeypatch):
    from types import SimpleNamespace

    ok = SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content='{"sentences": [], "unanswered_parts": []}'), finish_reason="stop")])
    completions = _install(monkeypatch, _rate_limit(1), ok)
    llm.structured("s", "u", answer_mod.AnswerOut, effort="low")
    assert completions.calls == 2

    completions = _install(monkeypatch, _rate_limit(1), _rate_limit(1))
    with pytest.raises(llm.RateLimited):
        llm.structured("s", "u", answer_mod.AnswerOut, effort="low")
    assert completions.calls == 2


def test_rate_limit_becomes_a_429_with_a_friendly_message():
    router = APIRouter()

    @router.get("/boom")
    def boom():
        raise llm.RateLimited(14.2)

    response = TestClient(server.create_app(router)).get("/boom")
    assert response.status_code == 429 and response.headers["retry-after"] == "15"
    assert response.json()["detail"] == "The assistant is busy right now. Please try again in about 15 seconds."
