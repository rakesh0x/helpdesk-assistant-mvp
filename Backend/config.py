"""Application settings, read from environment variables (or a .env file)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # --- Database ---------------------------------------------------------
    database_url: str = "postgresql://localhost:5432/helpdesk"
    db_pool_min: int = 1
    db_pool_max: int = 10

    # --- Source documents (§3.1: kept outside the application work tree) --
    source_dir: Path = BACKEND_DIR.parent / "data" / "source"
    max_upload_mb: int = 25

    # --- Chunking (§3.2.2; non-table chunking is still an open question) --
    chunk_size_chars: int = 1200
    chunk_overlap_chars: int = 150

    # --- Local models -----------------------------------------------------
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"

    # --- Retrieval (§4) -----------------------------------------------------
    dense_top_k: int = 30
    keyword_top_k: int = 30
    rrf_k: int = 60
    rerank_candidates: int = 20
    relevance_threshold: float = 0.5   # sigmoid of the cross-encoder score, 0..1
    final_top_k: int = 5

    # --- LLM (Groq Cloud) ---------------------------------------------------
    groq_api_key: str = ""
    llm_model: str = "openai/gpt-oss-120b"
    classifier_effort: str = "low"     # Groq reasoning_effort: low | medium | high
    answer_effort: str = "medium"
    llm_timeout_s: float = 60.0
    # On a rate limit (429), wait and retry once only if Groq asks for at most this long;
    # otherwise fail straight away so the user gets a "try again" message instead of a hang.
    llm_rate_limit_max_wait_s: float = 2.0

    # --- Answer cache (answer_cache.py) --------------------------------------
    answer_cache_enabled: bool = True
    answer_cache_ttl_s: float = 3600.0
    answer_cache_max_entries: int = 500

    # --- monday.com ticket sync (tickets.py); off unless both are set -------
    monday_api_token: str = ""
    monday_board_id: str = ""
    monday_timeout_s: float = 15.0

    # --- Keep-alive (keepalive.py) -----------------------------------------
    # Render's free plan sleeps after 15 min idle; ping /health more often than that.
    # The URL defaults to RENDER_EXTERNAL_URL (set by Render), so it is off when run elsewhere.
    keepalive_interval_s: float = 600.0   # 0 disables the HTTP ping
    # Neon's free plan suspends after 5 min idle and closes its connections. Ping the database
    # more often than that so the pool never holds a connection that Neon has already dropped.
    # Must stay below 300 s; 0 disables the database ping.
    keepalive_db_interval_s: float = 240.0
    keepalive_url: str = ""

    # --- Auth -------------------------------------------------------------
    # Comma-separated "user_id:api_key" pairs.
    user_api_keys: str = ""
    admin_api_keys: str = ""

    # --- Graph ------------------------------------------------------------
    graph_recursion_limit: int = 15


@lru_cache
def get_settings() -> Settings:
    return Settings()
