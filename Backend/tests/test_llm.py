"""Groq wrapper: request shape, strict schema, output validation, error mapping (no network)."""
from types import SimpleNamespace

import groq
import httpx
import pytest

import answer
import classifier
import llm


class FakeCompletions:
    def __init__(self, content=None, finish_reason="stop", exc=None):
        self.content, self.finish_reason, self.exc = content, finish_reason, exc
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        msg = SimpleNamespace(content=self.content)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=self.finish_reason)])


@pytest.fixture
def fake_client(monkeypatch):
    def install(**kw):
        completions = FakeCompletions(**kw)
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        monkeypatch.setattr(llm, "get_client", lambda: client)
        return completions
    return install


def test_strict_schema_requires_every_field_and_inlines_refs():
    schema = llm.strict_json_schema(classifier.ClassifierOut)
    assert "$defs" not in str(schema) and "$ref" not in str(schema)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"intents", "value_lookups", "clarification_question", "injection_risk"}
    item = schema["properties"]["value_lookups"]["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == {"category", "attribute", "question_part"}


def test_request_shape_and_parsed_output(fake_client):
    completions = fake_client(content='{"sentences": [{"text": "Hi.", "source_id": "chunk:1"}], "unanswered_parts": []}')
    out = llm.structured("sys", "user", answer.AnswerOut, effort="medium", max_tokens=123)
    assert out.sentences[0].source_id == "chunk:1"
    kw = completions.kwargs
    assert kw["model"] == "openai/gpt-oss-120b"
    assert kw["reasoning_effort"] == "medium" and kw["max_completion_tokens"] == 123
    assert kw["messages"][0] == {"role": "system", "content": "sys"}
    rf = kw["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["name"] == "AnswerOut"


@pytest.mark.parametrize("kwargs, message", [
    ({"content": '{"sentences": "nope"}'}, "did not match"),
    ({"content": ""}, "empty response"),
    ({"content": "{}", "finish_reason": "length"}, "cut off"),
])
def test_bad_outputs_raise_llm_error(fake_client, kwargs, message):
    fake_client(**kwargs)
    with pytest.raises(llm.LLMError, match=message):
        llm.structured("s", "u", answer.AnswerOut, effort="low")


def _status_error(cls, code):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    return cls("boom", response=httpx.Response(code, request=request), body=None)


@pytest.mark.parametrize("exc, message", [
    (_status_error(groq.AuthenticationError, 401), "GROQ_API_KEY"),
    (_status_error(groq.RateLimitError, 429), "rate limit"),
    (_status_error(groq.InternalServerError, 500), "Groq API error 500"),
    (groq.APIConnectionError(request=httpx.Request("POST", "https://api.groq.com")), "Could not reach"),
])
def test_api_errors_are_mapped(fake_client, exc, message):
    fake_client(exc=exc)
    with pytest.raises(llm.LLMError, match=message):
        llm.structured("s", "u", answer.AnswerOut, effort="low")


def test_missing_api_key(monkeypatch):
    from config import get_settings

    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(get_settings(), "groq_api_key", "")
    with pytest.raises(llm.LLMError, match="GROQ_API_KEY is not set"):
        llm.get_client()
