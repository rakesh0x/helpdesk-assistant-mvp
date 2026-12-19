"""Shared fixtures. DB tests use TEST_DATABASE_URL (default: local `helpdesk_test`).

The Groq API is never called in tests: `llm.structured` is replaced by a fake.
Embeddings and the reranker are the real local models.
"""
import os
import re
import tempfile
from pathlib import Path

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/helpdesk_test")
_SOURCE = tempfile.mkdtemp(prefix="helpdesk-src-")
os.environ.update({
    "DATABASE_URL": TEST_DB,
    "SOURCE_DIR": _SOURCE,
    "USER_API_KEYS": "alice:alice-key,bob:bob-key",
    "ADMIN_API_KEYS": "admin:admin-key",
    # Never reach the real monday.com API, even if Backend/.env has a token.
    "MONDAY_API_TOKEN": "",
    "MONDAY_BOARD_ID": "",
    # Keep-alive pings stay off in tests.
    "RENDER_EXTERNAL_URL": "",
    "KEEPALIVE_URL": "",
})

from config import get_settings  # noqa: E402

get_settings.cache_clear()

import db  # noqa: E402

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_docs"


def _db_available() -> bool:
    import psycopg

    try:
        with psycopg.connect(TEST_DB, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


DB_AVAILABLE = _db_available()


@pytest.fixture
def clean_db():
    if not DB_AVAILABLE:
        pytest.skip(f"test database not reachable at {TEST_DB}")
    db.init_pool(TEST_DB)
    with db.get_conn() as conn:
        conn.execute("TRUNCATE documents, chunks, policy_values, tickets, ticket_comments RESTART IDENTITY CASCADE")
    for f in Path(_SOURCE).iterdir():
        f.unlink()
    yield
    import graph

    graph._graph = None  # fresh in-memory checkpointer per test


@pytest.fixture
def source_dir() -> Path:
    return Path(_SOURCE)


@pytest.fixture
def sample_corpus(clean_db, source_dir):
    """Index the three sample documents and load the sample policy table."""
    import shutil

    import ingest

    paths = []
    for name in ("it_policy.md", "hr_policy.md", "employee_handbook.pdf"):
        dest = source_dir / name
        shutil.copyfile(SAMPLE_DIR / name, dest)
        paths.append(dest)
    results = ingest.ingest_files(paths)
    assert all(r.status == "indexed" for r in results), results
    ingest.load_policy_values_csv((SAMPLE_DIR / "policy_values.csv").read_text())
    return results


# --------------------------------------------------------------------------- fake LLM

class FakeLLM:
    """Stands in for llm.structured.

    classifier: looks up the latest message in `self.routes` (substring match) -> ClassifierOut kwargs.
    answer: one cited sentence per source in the prompt, plus one uncited sentence (must be dropped).
    """

    def __init__(self):
        self.routes: dict[str, dict] = {}
        self.calls: list[str] = []
        self.unanswered: list[str] = []
        self.prompts: list[str] = []

    def __call__(self, system, user, schema, *, effort, max_tokens=8000):
        import answer
        import classifier

        self.prompts.append(user)
        if schema is classifier.ClassifierOut:
            self.calls.append("classify")
            latest = user.rsplit("LATEST MESSAGE:\n", 1)[-1].strip()
            for needle, out in self.routes.items():
                if needle.lower() in latest.lower():
                    return classifier.ClassifierOut(**{"value_lookups": [], "clarification_question": None,
                                                       "injection_risk": "none", **out})
            return classifier.ClassifierOut(intents=["needs_clarification"], value_lookups=[],
                                            clarification_question="What exactly do you need?",
                                            injection_risk="none")
        if schema is answer.AnswerOut:
            self.calls.append("answer")
            ids = re.findall(r'<source id="([^"]+)">', user)
            sentences = [answer.SentenceOut(text=f"Fact from {sid}.", source_id=sid) for sid in ids]
            sentences.append(answer.SentenceOut(text="An unsupported claim.", source_id=None))
            sentences.append(answer.SentenceOut(text="A made-up citation.", source_id="chunk:999999"))
            unanswered = list(self.unanswered)
            if not ids:
                sentences, unanswered = [], ["everything"]
            return answer.AnswerOut(sentences=sentences, unanswered_parts=unanswered)
        raise AssertionError(f"unexpected schema {schema}")


@pytest.fixture
def fake_llm(monkeypatch):
    import llm

    fake = FakeLLM()
    monkeypatch.setattr(llm, "structured", fake)
    return fake


@pytest.fixture(autouse=True)
def _empty_answer_cache():
    """Answers cached by one test must not be served to the next."""
    import answer_cache

    answer_cache.clear()
    yield
    answer_cache.clear()
