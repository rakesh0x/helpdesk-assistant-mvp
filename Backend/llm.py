"""Thin wrapper around the Groq SDK for structured (Pydantic-validated) outputs.

Uses Groq's strict JSON-schema mode (`response_format={"type": "json_schema", ...}`), so the
reply is constrained to the schema, then validated again with Pydantic.
"""
from __future__ import annotations

import copy
import logging
import threading
import time
from typing import Any, TypeVar

import groq
from pydantic import BaseModel, ValidationError

from config import get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_client: groq.Groq | None = None
_lock = threading.Lock()


class LLMError(RuntimeError):
    """The model call failed, was refused, or returned unparseable output."""


class RateLimited(LLMError):
    """Groq's rate limit was hit; `retry_after_s` is how long Groq asked us to wait (if known)."""

    def __init__(self, retry_after_s: float | None):
        super().__init__("Groq rate limit reached")
        self.retry_after_s = retry_after_s


def get_client() -> groq.Groq:
    global _client
    if _client is None:
        with _lock:
            if _client is None:
                settings = get_settings()
                if not settings.groq_api_key:
                    raise LLMError("GROQ_API_KEY is not set (add it to Backend/.env or the environment)")
                # max_retries=0: the SDK would silently sleep through rate limits (often 10-20 s).
                # Retries are handled in structured() instead.
                _client = groq.Groq(
                    api_key=settings.groq_api_key, timeout=settings.llm_timeout_s, max_retries=0
                )
    return _client


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema -> strict-mode schema: refs inlined, every property required,
    no additional properties, no titles."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            node = {k: walk(v) for k, v in node.items() if k not in ("title", "default")}
            if node.get("type") == "object":
                node["additionalProperties"] = False
                node["required"] = list(node.get("properties", {}).keys())
            return node
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def _retry_after_s(exc: groq.APIStatusError) -> float | None:
    try:
        return max(0.0, float(exc.response.headers.get("retry-after", "")))
    except (TypeError, ValueError):
        return None


def _create_with_retry(**kwargs: Any) -> Any:
    """One retry for a brief rate limit, a server error or a dropped connection; never a long wait."""
    max_wait = get_settings().llm_rate_limit_max_wait_s
    for attempt in (1, 2):
        try:
            return get_client().chat.completions.create(**kwargs)
        except groq.RateLimitError as exc:
            wait = _retry_after_s(exc)
            if attempt == 2 or wait is None or wait > max_wait:
                raise RateLimited(wait) from exc
            time.sleep(wait)
        except (groq.InternalServerError, groq.APIConnectionError):
            if attempt == 2:
                raise
            time.sleep(0.5)


def structured(system: str, user: str, schema: type[T], *, effort: str, max_tokens: int = 8000) -> T:
    """One chat completion whose reply is validated against `schema`."""
    settings = get_settings()
    try:
        response = _create_with_retry(
            model=settings.llm_model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": strict_json_schema(schema), "strict": True},
            },
            reasoning_effort=effort,
            max_completion_tokens=max_tokens,
        )
    except groq.AuthenticationError as exc:
        raise LLMError("Groq API key missing or invalid (GROQ_API_KEY)") from exc
    except groq.APIStatusError as exc:
        raise LLMError(f"Groq API error {exc.status_code}: {exc.message}") from exc
    except groq.APIConnectionError as exc:
        raise LLMError("Could not reach the Groq API") from exc
    except groq.GroqError as exc:
        raise LLMError(f"Groq call failed: {exc}") from exc

    if not response.choices:
        raise LLMError("Groq returned no choices")
    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise LLMError("Model response was cut off (max_completion_tokens)")
    content = choice.message.content
    if not content:
        raise LLMError("Model returned an empty response")
    try:
        return schema.model_validate_json(content)
    except ValidationError as exc:
        raise LLMError(f"Model output did not match the {schema.__name__} schema: {exc}") from exc
