"""In-memory cache of complete answers, keyed by the normalised question.

A repeated question is answered from here without calling the LLM (no classifier, retrieval or
answer call), which saves time and rate-limit budget. Only fully answered policy questions are
stored (see graph.run_turn). Entries expire after a TTL and the whole cache is cleared whenever
documents or policy values change, so a cached answer never outlives its sources for long.
Per process: each worker has its own cache and it is empty after a restart.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import OrderedDict
from typing import Any

from config import get_settings

MIN_WORDS = 3  # shorter messages ("yes", "and laptops?") depend on the conversation

_lock = threading.Lock()
_entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()


def cache_key(question: str) -> str | None:
    """Lowercase, no punctuation, single spaces. None if the question is too short to cache."""
    text = unicodedata.normalize("NFKC", question).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    words = text.split()
    return " ".join(words) if len(words) >= MIN_WORDS else None


def get(question: str) -> dict[str, Any] | None:
    settings = get_settings()
    key = cache_key(question)
    if not settings.answer_cache_enabled or key is None:
        return None
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            return None
        stored_at, value = entry
        if time.monotonic() - stored_at > settings.answer_cache_ttl_s:
            del _entries[key]
            return None
        _entries.move_to_end(key)
        return value


def put(question: str, value: dict[str, Any]) -> None:
    settings = get_settings()
    key = cache_key(question)
    if not settings.answer_cache_enabled or key is None:
        return
    with _lock:
        _entries[key] = (time.monotonic(), value)
        _entries.move_to_end(key)
        while len(_entries) > settings.answer_cache_max_entries:
            _entries.popitem(last=False)


def clear() -> None:
    with _lock:
        _entries.clear()
