"""Helpdesk tickets (SPEC §6). MVP: stored in a local `tickets` table instead of Zendesk/Intercom."""
from __future__ import annotations

from db import get_conn


def create_ticket(thread_id: str, user_id: str, body: str) -> int:
    with get_conn() as conn, conn.transaction():
        ticket_id = conn.execute(
            "INSERT INTO tickets (thread_id, user_id) VALUES (%s, %s) RETURNING ticket_id",
            (thread_id, user_id),
        ).fetchone()["ticket_id"]
        conn.execute("INSERT INTO ticket_comments (ticket_id, body) VALUES (%s, %s)", (ticket_id, body))
    return ticket_id


def add_comment(ticket_id: int, body: str) -> None:
    with get_conn() as conn:
        conn.execute("INSERT INTO ticket_comments (ticket_id, body) VALUES (%s, %s)", (ticket_id, body))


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
            SELECT t.ticket_id, t.thread_id, t.user_id, t.status, t.created_at,
                   (SELECT body FROM ticket_comments c WHERE c.ticket_id = t.ticket_id ORDER BY id LIMIT 1) AS summary,
                   (SELECT count(*) FROM ticket_comments c WHERE c.ticket_id = t.ticket_id) AS num_comments
            FROM tickets t
            WHERE %(user_id)s::text IS NULL OR t.user_id = %(user_id)s
            ORDER BY t.created_at DESC
            LIMIT %(limit)s
            """,
            {"user_id": user_id, "limit": limit},
        ).fetchall()
