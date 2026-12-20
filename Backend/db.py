"""Postgres connection pool and schema (PGVector + full-text search)."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from config import get_settings

log = logging.getLogger(__name__)

_pool: ConnectionPool | None = None


class DatabaseError(RuntimeError):
    """Raised when the database is unreachable or a query fails."""


def _configure(conn: psycopg.Connection) -> None:
    register_vector(conn)


def schema_sql(embedding_dim: int) -> str:
    return f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    doc_id        TEXT PRIMARY KEY,
    file_name     TEXT NOT NULL UNIQUE,
    source        TEXT NOT NULL DEFAULT 'upload',
    file_checksum TEXT NOT NULL,
    num_chunks    INTEGER NOT NULL DEFAULT 0,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    indexed_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id      BIGSERIAL PRIMARY KEY,
    doc_id        TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    chunk_index   INTEGER NOT NULL,
    section       TEXT,
    page          INTEGER,
    is_table      BOOLEAN NOT NULL DEFAULT FALSE,
    content       TEXT NOT NULL,
    chunk_hash    TEXT NOT NULL,
    embedding     vector({embedding_dim}) NOT NULL,
    search_vector tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (doc_id, chunk_hash)
);

CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_search_vector_gin
    ON chunks USING gin (search_vector);
CREATE INDEX IF NOT EXISTS chunks_doc_id ON chunks (doc_id);

CREATE TABLE IF NOT EXISTS policy_values (
    id         SERIAL PRIMARY KEY,
    category   TEXT NOT NULL,
    attribute  TEXT NOT NULL,
    value      TEXT NOT NULL,
    unit       TEXT,
    source     TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (category, attribute)
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id  BIGSERIAL PRIMARY KEY,
    thread_id  TEXT NOT NULL,
    user_id    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- monday.com board item this ticket is mirrored to (NULL when sync is off or failed).
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS monday_item_id BIGINT;

CREATE TABLE IF NOT EXISTS ticket_comments (
    id         BIGSERIAL PRIMARY KEY,
    ticket_id  BIGINT NOT NULL REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    body       TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def init_pool(database_url: str | None = None) -> ConnectionPool:
    """Open the global pool and make sure the schema exists. Safe to call twice."""
    global _pool
    if _pool is not None:
        return _pool
    settings = get_settings()
    url = database_url or settings.database_url
    try:
        # Create the extension before registering the vector type on pooled connections.
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(schema_sql(settings.embedding_dim))
        _pool = ConnectionPool(
            url,
            min_size=settings.db_pool_min,
            max_size=settings.db_pool_max,
            configure=_configure,
            # Neon closes idle connections when its compute suspends. Check each borrowed
            # connection so the pool discards a dead one and opens a fresh one instead of
            # handing it to a request (which used to surface as "Database unavailable").
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    except psycopg.Error as exc:
        raise DatabaseError(f"Could not initialise the database: {exc}") from exc
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """Borrow a pooled connection. The block runs in one transaction (committed on success)."""
    pool = _pool or init_pool()
    try:
        with pool.connection() as conn:
            yield conn
    except (psycopg.OperationalError, PoolTimeout) as exc:
        raise DatabaseError(f"Database unavailable: {exc}") from exc


def ping() -> None:
    """Run a trivial query, waking a suspended database if necessary (keepalive.py)."""
    with get_conn() as conn:
        conn.execute("SELECT 1")
