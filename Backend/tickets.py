"""Helpdesk tickets (SPEC §6).

Postgres (`tickets`, `ticket_comments`) is the source of truth: it holds the owner, the thread and
the comments, and every read and ownership check uses it. When MONDAY_API_TOKEN and
MONDAY_BOARD_ID are set, each ticket is also mirrored to a monday.com board item (comments become
item updates) so the IT team can work it there; the item id is kept in `tickets.monday_item_id`.

A monday.com failure never loses a ticket: the local row is committed first, the error is logged,
and `monday_item_id` stays NULL.
"""
from __future__ import annotations

import json
import logging

import httpx

from config import get_settings
from db import get_conn

log = logging.getLogger("helpdesk.tickets")

MONDAY_URL = "https://api.monday.com/v2"


class MondayError(RuntimeError):
    pass

def monday_enabled() -> bool:
    s = get_settings()
    return bool(s.monday_api_token and s.monday_board_id)


def _gql(query: str, variables: dict) -> dict:
    s = get_settings()
    try:
        r = httpx.post(MONDAY_URL, json={"query": query, "variables": variables},
                       headers={"Authorization": s.monday_api_token}, timeout=s.monday_timeout_s)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MondayError(f"monday.com request failed: {exc}") from exc
    if data.get("errors"):  # GraphQL reports errors in the body, usually with HTTP 200
        raise MondayError(f"monday.com API error: {data['errors']}")
    return data["data"]


def _monday_create_item(name: str) -> int:
    q = """mutation ($board: ID!, $name: String!) {
             create_item(board_id: $board, item_name: $name) { id } }"""
    data = _gql(q, {"board": str(get_settings().monday_board_id), "name": name})
    return int(data["create_item"]["id"])


def _monday_add_update(item_id: int, body: str) -> None:
    q = """mutation ($item: ID!, $body: String!) {
             create_update(item_id: $item, body: $body) { id } }"""
    _gql(q, {"item": str(item_id), "body": body})


def _item_name(body: str) -> str:
    first = body.splitlines()[0] if body else "Helpdesk ticket"
    return first.removeprefix("Question: ").strip()[:200] or "Helpdesk ticket"


def _log_failure(action: str, ticket_id: int, exc: Exception) -> None:
    log.error(json.dumps({"event": "monday_sync_failed", "action": action,
                          "ticket_id": ticket_id, "error": str(exc)[:500]}))


# --------------------------------------------------------------------------- tickets

def create_ticket(thread_id: str, user_id: str, body: str) -> int:
    with get_conn() as conn, conn.transaction():
        ticket_id = conn.execute(
            "INSERT INTO tickets (thread_id, user_id) VALUES (%s, %s) RETURNING ticket_id",
            (thread_id, user_id),
        ).fetchone()["ticket_id"]
        conn.execute("INSERT INTO ticket_comments (ticket_id, body) VALUES (%s, %s)", (ticket_id, body))

    # Network calls happen after the commit, so no DB connection is held while waiting.
    if monday_enabled():
        try:
            item_id = _monday_create_item(_item_name(body))
            _monday_add_update(item_id, f"Helpdesk ticket #{ticket_id}\nuser: {user_id}\n"
                                        f"thread: {thread_id}\n\n{body}")
            with get_conn() as conn:
                conn.execute("UPDATE tickets SET monday_item_id = %s WHERE ticket_id = %s",
                             (item_id, ticket_id))
        except MondayError as exc:
            _log_failure("create", ticket_id, exc)
    return ticket_id


def add_comment(ticket_id: int, body: str) -> None:
    with get_conn() as conn:
        conn.execute("INSERT INTO ticket_comments (ticket_id, body) VALUES (%s, %s)", (ticket_id, body))
        row = conn.execute("SELECT monday_item_id FROM tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()

    item_id = row["monday_item_id"] if row else None
    if item_id and monday_enabled():
        try:
            _monday_add_update(item_id, body)
        except MondayError as exc:
            _log_failure("comment", ticket_id, exc)


def get_ticket(ticket_id: int) -> dict | None:
    with get_conn() as conn:
        ticket = conn.execute("SELECT * FROM tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()
        if ticket is None:
            return None
        ticket["comments"] = conn.execute(
            "SELECT body, created_at FROM ticket_comments WHERE ticket_id = %s ORDER BY id", (ticket_id,)
        ).fetchall()
    return ticket


def list_tickets(user_id: str | None = None, limit: int = 100) -> list[dict]:
    """Tickets newest first with their first comment as a summary; all users' tickets when user_id is None."""
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT t.ticket_id, t.thread_id, t.user_id, t.status, t.monday_item_id, t.created_at,
                   (SELECT body FROM ticket_comments c WHERE c.ticket_id = t.ticket_id ORDER BY id LIMIT 1) AS summary,
                   (SELECT count(*) FROM ticket_comments c WHERE c.ticket_id = t.ticket_id) AS num_comments
            FROM tickets t
            WHERE %(user_id)s::text IS NULL OR t.user_id = %(user_id)s
            ORDER BY t.created_at DESC
            LIMIT %(limit)s
            """,
            {"user_id": user_id, "limit": limit},
        ).fetchall()
