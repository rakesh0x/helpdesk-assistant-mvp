"""Structured policy lookup (SPEC §5).

A fixed, parameterised `get_policy_value(category, attribute)` tool. The LLM only chooses
(category, attribute) from the keys listed in `list_policy_keys`; it never writes SQL.
Every query runs inside a READ ONLY transaction.

MVP note: the spec calls this the "Postgres MCP" route. The MVP calls Postgres directly with
the same contract (fixed tool, read-only); moving it behind an MCP server later does not change
the graph.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from db import get_conn


@dataclass
class PolicyValue:
    category: str
    attribute: str
    value: str
    unit: str | None
    source: str | None

    @property
    def source_id(self) -> str:
        return f"policy_table:{self.category}/{self.attribute}"

    def as_text(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        return f"{self.category} / {self.attribute} = {self.value}{unit}"

    def citation(self) -> dict:
        return {
            "source_id": self.source_id,
            "type": "policy_table",
            "category": self.category,
            "attribute": self.attribute,
            "source": self.source,
        }


def _norm(text: str) -> str:
    return re.sub(r"\s+", "_", text.strip().lower())


def get_policy_value(category: str, attribute: str) -> PolicyValue | None:
    with get_conn() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        row = conn.execute(
            "SELECT category, attribute, value, unit, source FROM policy_values "
            "WHERE category = %s AND attribute = %s",
            (_norm(category), _norm(attribute)),
        ).fetchone()
    return PolicyValue(**row) if row else None


def list_policy_keys() -> list[tuple[str, str]]:
    """All (category, attribute) pairs, shown to the classifier so it can pick valid keys."""
    with get_conn() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        rows = conn.execute(
            "SELECT category, attribute FROM policy_values ORDER BY category, attribute"
        ).fetchall()
    return [(r["category"], r["attribute"]) for r in rows]


def list_policy_values() -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT category, attribute, value, unit, source, updated_at FROM policy_values "
            "ORDER BY category, attribute"
        ).fetchall()
