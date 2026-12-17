"""Hybrid retrieval pipeline (SPEC §4).

    query -> normalise + embed -> dense (PGVector) + keyword (tsvector) -> RRF
          -> cross-encoder rerank -> relevance threshold -> top K

Each stage is a separate function so it can be tested and tuned on its own.
`search_policy_docs` runs the whole pipeline.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Sequence

import psycopg

from config import get_settings
from db import get_conn
from embeddings import embed_query, rerank_scores

log = logging.getLogger(__name__)

_CHUNK_COLUMNS = "c.chunk_id, c.doc_id, d.file_name, c.section, c.page, c.is_table, c.content"


@dataclass
class Candidate:
    chunk_id: int
    doc_id: str
    file_name: str
    section: str | None
    page: int | None
    is_table: bool
    content: str
    dense_rank: int | None = None
    keyword_rank: int | None = None
    rrf_score: float = 0.0
    rerank_score: float | None = None

    @property
    def source_id(self) -> str:
        return f"chunk:{self.chunk_id}"

    def citation(self) -> dict:
        return {
            "source_id": self.source_id,
            "type": "document",
            "doc_id": self.doc_id,
            "file_name": self.file_name,
            "section": self.section,
            "page": self.page,
        }


@dataclass
class RetrievalResult:
    query: str
    chunks: list[Candidate]                      # passed the threshold, best first
    top_scores: list[float] = field(default_factory=list)  # best rerank scores (for logging/tuning)
    dense_hits: int = 0
    keyword_hits: int = 0

    @property
    def found(self) -> bool:
        return bool(self.chunks)


# --------------------------------------------------------------------------- 1. query processing

_REDACTION_TOKEN = re.compile(r"\[REDACTED_[A-Z_]+\]")


def normalize_query(query: str) -> str:
    """NFKC, drop PII placeholders (they carry no meaning and badly hurt reranker scores), collapse spaces."""
    query = unicodedata.normalize("NFKC", query).replace("\x00", "")
    query = _REDACTION_TOKEN.sub(" ", query)
    return re.sub(r"\s+", " ", query).strip()


# --------------------------------------------------------------------------- 2. dense retrieval

def dense_search(conn: psycopg.Connection, query_vector: Sequence[float], k: int) -> list[Candidate]:
    rows = conn.execute(
        f"""
        SELECT {_CHUNK_COLUMNS}
          FROM chunks c JOIN documents d USING (doc_id)
         ORDER BY c.embedding <=> %s::vector
         LIMIT %s
        """,
        (list(query_vector), k),
    ).fetchall()
    return [Candidate(**row, dense_rank=i) for i, row in enumerate(rows, start=1)]


# --------------------------------------------------------------------------- 3. keyword retrieval

def keyword_search(conn: psycopg.Connection, query: str, k: int) -> list[Candidate]:
    """Postgres full-text search; websearch_to_tsquery never raises on user syntax (SPEC §4.1)."""
    rows = conn.execute(
        f"""
        WITH q AS (SELECT websearch_to_tsquery('english', %s) AS tsq)
        SELECT {_CHUNK_COLUMNS}
          FROM chunks c JOIN documents d USING (doc_id), q
         WHERE c.search_vector @@ q.tsq
         ORDER BY ts_rank_cd(c.search_vector, q.tsq) DESC, c.chunk_id
         LIMIT %s
        """,
        (query, k),
    ).fetchall()
    if not rows:
        # Natural questions AND every term together; retry with OR so one keyword can match.
        terms = re.findall(r"[A-Za-z0-9]+", query)
        if len(terms) > 1:
            rows = conn.execute(
                f"""
                WITH q AS (SELECT websearch_to_tsquery('english', %s) AS tsq)
                SELECT {_CHUNK_COLUMNS}
                  FROM chunks c JOIN documents d USING (doc_id), q
                 WHERE c.search_vector @@ q.tsq
                 ORDER BY ts_rank_cd(c.search_vector, q.tsq) DESC, c.chunk_id
                 LIMIT %s
                """,
                (" or ".join(terms), k),
            ).fetchall()
    return [Candidate(**row, keyword_rank=i) for i, row in enumerate(rows, start=1)]


# --------------------------------------------------------------------------- 4. RRF

def reciprocal_rank_fusion(ranked_lists: Sequence[Sequence[Candidate]], k: int = 60) -> list[Candidate]:
    """Merge ranked lists by rank only: score = sum(1 / (k + rank)). Scores are NOT relevance (§4.2)."""
    merged: dict[int, Candidate] = {}
    for ranked in ranked_lists:
        for rank, cand in enumerate(ranked, start=1):
            target = merged.get(cand.chunk_id)
            if target is None:
                target = merged[cand.chunk_id] = Candidate(**{**cand.__dict__, "rrf_score": 0.0})
            target.rrf_score += 1.0 / (k + rank)
            if cand.dense_rank is not None:
                target.dense_rank = cand.dense_rank
            if cand.keyword_rank is not None:
                target.keyword_rank = cand.keyword_rank
    return sorted(merged.values(), key=lambda c: (-c.rrf_score, c.chunk_id))


# --------------------------------------------------------------------------- 5. rerank

def rerank(
    query: str,
    candidates: Sequence[Candidate],
    scorer: Callable[[str, Sequence[str]], list[float]] = rerank_scores,
) -> list[Candidate]:
    scores = scorer(query, [c.content for c in candidates])
    for cand, score in zip(candidates, scores):
        cand.rerank_score = score
    return sorted(candidates, key=lambda c: -(c.rerank_score or 0.0))


# --------------------------------------------------------------------------- 6. threshold

def apply_threshold(candidates: Sequence[Candidate], threshold: float, top_k: int) -> list[Candidate]:
    """Drop chunks below the relevance threshold; return at most top_k (SPEC §4.4)."""
    kept = [c for c in candidates if c.rerank_score is not None and c.rerank_score >= threshold]
    return kept[:top_k]


# --------------------------------------------------------------------------- pipeline

def search_policy_docs(query: str, threshold: float | None = None) -> RetrievalResult:
    settings = get_settings()
    query = normalize_query(query)
    if not query:
        return RetrievalResult(query, [])
    query_vector = embed_query(query)
    with get_conn() as conn:
        dense = dense_search(conn, query_vector, settings.dense_top_k)
        keyword = keyword_search(conn, query, settings.keyword_top_k)
    fused = reciprocal_rank_fusion([dense, keyword], k=settings.rrf_k)[: settings.rerank_candidates]
    reranked = rerank(query, fused) if fused else []
    kept = apply_threshold(
        reranked,
        settings.relevance_threshold if threshold is None else threshold,
        settings.final_top_k,
    )
    result = RetrievalResult(
        query=query,
        chunks=kept,
        top_scores=[round(c.rerank_score or 0.0, 4) for c in reranked[:5]],
        dense_hits=len(dense),
        keyword_hits=len(keyword),
    )
    log.debug("retrieval %r: dense=%d keyword=%d kept=%d top=%s",
              query, result.dense_hits, result.keyword_hits, len(kept), result.top_scores)
    return result
