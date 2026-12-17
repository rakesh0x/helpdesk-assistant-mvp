"""Local embedding model and cross-encoder reranker (fastembed / ONNX, CPU).

Models are loaded lazily, once per process, on first use.
"""
from __future__ import annotations

import math
import threading
from typing import Sequence

from config import get_settings

_lock = threading.Lock()
_embedder = None
_reranker = None


class ModelError(RuntimeError):
    """Raised when a local model cannot be loaded or run."""


def _get_embedder():
    global _embedder
    if _embedder is None:
        with _lock:
            if _embedder is None:
                from fastembed import TextEmbedding

                try:
                    _embedder = TextEmbedding(get_settings().embedding_model)
                except Exception as exc:  # download / ONNX load failures
                    raise ModelError(f"Could not load embedding model: {exc}") from exc
    return _embedder


def _get_reranker():
    global _reranker
    if _reranker is None:
        with _lock:
            if _reranker is None:
                from fastembed.rerank.cross_encoder import TextCrossEncoder

                try:
                    _reranker = TextCrossEncoder(get_settings().reranker_model)
                except Exception as exc:
                    raise ModelError(f"Could not load reranker model: {exc}") from exc
    return _reranker


def embed_passages(texts: Sequence[str]) -> list[list[float]]:
    """Embeddings for document chunks (indexing side)."""
    if not texts:
        return []
    try:
        return [v.tolist() for v in _get_embedder().passage_embed(list(texts))]
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(f"Embedding failed: {exc}") from exc


def embed_query(text: str) -> list[float]:
    """Embedding for a search query (adds the model's query instruction)."""
    try:
        return next(iter(_get_embedder().query_embed([text]))).tolist()
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(f"Query embedding failed: {exc}") from exc


def rerank_scores(query: str, passages: Sequence[str]) -> list[float]:
    """Cross-encoder relevance for each (query, passage) pair, squashed to 0..1."""
    if not passages:
        return []
    try:
        logits = list(_get_reranker().rerank(query, list(passages)))
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(f"Reranking failed: {exc}") from exc
    return [1.0 / (1.0 + math.exp(-x)) for x in logits]
