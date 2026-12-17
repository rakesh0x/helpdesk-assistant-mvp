"""API endpoints and entry point.

Run:  .venv/bin/uvicorn main:app --reload        (from the Backend/ directory)
"""
from __future__ import annotations

import uuid
import os

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from dotenv import load_dotenv

load_dotenv()

user_api_key = os.getenv('USER_API_KEY')

import graph
import ingest
import tickets
from auth import Principal, authenticate, require_admin, require_user
from config import get_settings
from policy_values import list_policy_values
from server import create_app

public = APIRouter()
# Every route on this router requires a valid API key.
api = APIRouter(dependencies=[Depends(authenticate)])


@public.get("/health")
def health() -> dict:
    return {"status": "ok"}
    print(user_api_key)


@api.get("/me")
def me(principal: Principal = Depends(authenticate)) -> dict:
    """Who the API key belongs to; the UI uses it to verify a key and show admin pages."""
    return {"user_id": principal.user_id, "is_admin": principal.is_admin}



# --------------------------------------------------------------------------- chat

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(default=None, max_length=100)


class ResumeRequest(BaseModel):
    decision: str = Field(pattern="^(yes|no)$")


@api.post("/chat")
def chat(req: ChatRequest, principal: Principal = Depends(require_user)) -> dict:
    """One request per user message; the graph decides which retrieval paths to run."""
    thread_id = req.thread_id or uuid.uuid4().hex
    return graph.run_turn(thread_id, principal.user_id, req.message.strip())


@api.post("/chat/{thread_id}/resume")
def resume(thread_id: str, req: ResumeRequest, principal: Principal = Depends(require_user)) -> dict:
    """Answer a pending 'raise a ticket?' question (SPEC §6.2)."""
    return graph.resume_turn(thread_id, principal.user_id, req.decision)


@api.get("/tickets")
def list_tickets(principal: Principal = Depends(require_user)) -> dict:
    """The caller's tickets (admins see everyone's)."""
    return {"tickets": tickets.list_tickets(None if principal.is_admin else principal.user_id)}


@api.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, principal: Principal = Depends(require_user)) -> dict:
    ticket = tickets.get_ticket(ticket_id)
    if ticket is None or (ticket["user_id"] != principal.user_id and not principal.is_admin):
        raise HTTPException(404, "Ticket not found")
    return ticket


# --------------------------------------------------------------------------- admin: documents

@api.post("/admin/documents", dependencies=[Depends(require_admin)])
async def upload_documents(files: list[UploadFile] = File(...)) -> dict:
    """Upload one or more documents (.pdf/.md/.txt); each is stored and indexed."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    results = []
    for upload in files:
        name = upload.filename or "unnamed"
        try:
            data = await upload.read(limit + 1)
            path = ingest.save_upload(name, data)
        except ingest.IngestError as exc:
            results.append(ingest.IngestResult(name, "failed", error=str(exc)))
            continue
        # Parsing/embedding is CPU-bound: keep it off the event loop.
        results.extend(await run_in_threadpool(ingest.ingest_files, [path], "upload"))
    return {"results": [r.__dict__ for r in results]}


@api.get("/admin/documents", dependencies=[Depends(require_admin)])
def list_documents() -> dict:
    return {"documents": ingest.list_documents()}


@api.delete("/admin/documents/{doc_id}", dependencies=[Depends(require_admin)])
def delete_document(doc_id: str) -> dict:
    result = ingest.delete_document(doc_id)
    if result is None:
        raise HTTPException(404, "Document not found")
    return result.__dict__


@api.post("/admin/sync", dependencies=[Depends(require_admin)])
def sync_documents() -> dict:
    """Re-index new/changed files in SOURCE_DIR and drop deleted ones (SPEC §3.3)."""
    return {"results": [r.__dict__ for r in ingest.sync_source_dir()]}


# --------------------------------------------------------------------------- admin: policy table

@api.post("/admin/policy-values", dependencies=[Depends(require_admin)])
async def upload_policy_values(file: UploadFile = File(...)) -> dict:
    """CSV with header category,attribute,value[,unit][,source]."""
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "CSV too large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "CSV must be UTF-8") from exc
    return {"upserted": await run_in_threadpool(ingest.load_policy_values_csv, text)}


@api.get("/admin/policy-values", dependencies=[Depends(require_admin)])
def get_policy_values() -> dict:
    return {"policy_values": list_policy_values()}


app = create_app(api, public)
