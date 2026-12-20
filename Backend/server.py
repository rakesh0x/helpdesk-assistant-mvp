"""FastAPI application setup: logging, DB pool lifecycle, error handlers."""
from __future__ import annotations

import logging
import math
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

import db
import keepalive
from embeddings import ModelError
from graph import EmptyMessage, NoPendingDecision, ThreadAccessError
from ingest import IngestError
from llm import LLMError, RateLimited

log = logging.getLogger("helpdesk")


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_pool()
    pingers = keepalive.start()
    yield
    await keepalive.stop(pingers)
    db.close_pool()


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": message})


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(IngestError)
    async def _ingest(_: Request, exc: IngestError):
        return _error(400, str(exc))

    @app.exception_handler(EmptyMessage)
    async def _empty(_: Request, exc: EmptyMessage):
        return _error(422, str(exc))

    @app.exception_handler(ThreadAccessError)
    async def _thread(_: Request, exc: ThreadAccessError):
        return _error(403, str(exc))

    @app.exception_handler(NoPendingDecision)
    async def _no_pending(_: Request, exc: NoPendingDecision):
        return _error(409, str(exc))

    @app.exception_handler(RateLimited)
    async def _rate_limited(_: Request, exc: RateLimited):
        seconds = max(1, math.ceil(exc.retry_after_s)) if exc.retry_after_s is not None else None
        log.warning("LLM rate limited (retry after %s s)", seconds)
        when = f"in about {seconds} seconds" if seconds else "in a moment"
        response = _error(429, f"The assistant is busy right now. Please try again {when}.")
        if seconds:
            response.headers["Retry-After"] = str(seconds)
        return response

    @app.exception_handler(LLMError)
    async def _llm(_: Request, exc: LLMError):
        log.error("LLM error: %s", exc)
        return _error(503, f"Language model unavailable: {exc}")

    @app.exception_handler(ModelError)
    async def _model(_: Request, exc: ModelError):
        log.error("Local model error: %s", exc)
        return _error(503, f"Embedding/reranker model unavailable: {exc}")

    @app.exception_handler(db.DatabaseError)
    async def _db(_: Request, exc: db.DatabaseError):
        log.error("Database error: %s", exc)
        return _error(503, "Database unavailable")


def create_app(router: APIRouter, public_router: APIRouter | None = None) -> FastAPI:
    _configure_logging()
    app = FastAPI(title="IT Helpdesk Agent", version="0.1.0", lifespan=lifespan)
    register_error_handlers(app)
    if public_router is not None:
        app.include_router(public_router)
    app.include_router(router)
    return app
