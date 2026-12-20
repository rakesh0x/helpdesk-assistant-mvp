"""Keep a Render free-plan instance and its Neon database awake.

Render spins a free web service down after 15 minutes without inbound traffic. A request to the
service's public URL goes through Render's proxy, so it counts as traffic even when the service
sends it to itself. Render sets RENDER_EXTERNAL_URL on every web service, so this needs no
configuration there and does nothing anywhere else (local runs, tests).

Neon's free plan suspends its compute after 5 minutes idle and closes its connections. A pool
holding one of those closed connections used to fail the next request with "Database unavailable",
so the same keep-alive loop also runs a trivial SELECT every 4 minutes. The database ping must stay
below 300 s to keep Neon from suspending.
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress

import httpx

import db
from config import get_settings

log = logging.getLogger("helpdesk.keepalive")


def base_url() -> str | None:
    """The service's public URL, or None when keep-alive is off (not on Render)."""
    s = get_settings()
    base = s.keepalive_url or os.environ.get("RENDER_EXTERNAL_URL", "")
    return base.rstrip("/") or None


def target_url() -> str | None:
    """The /health URL to ping, or None when the HTTP ping is disabled."""
    base = base_url()
    if base is None or get_settings().keepalive_interval_s <= 0:
        return None
    return base + "/health"


def db_interval() -> float:
    """Seconds between database pings, or 0 when the database ping is off."""
    if base_url() is None:
        return 0.0
    return get_settings().keepalive_db_interval_s


async def ping_forever(url: str, interval_s: float) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            await asyncio.sleep(interval_s)
            try:
                r = await client.get(url)
                if r.status_code != 200:
                    log.warning("keep-alive ping to %s returned %s", url, r.status_code)
            except httpx.HTTPError as exc:
                log.warning("keep-alive ping to %s failed: %s", url, exc)


async def ping_db_forever(interval_s: float) -> None:
    while True:
        await asyncio.sleep(interval_s)
        try:
            # db.ping() is blocking (it may have to wake a suspended Neon compute).
            await asyncio.to_thread(db.ping)
        except Exception as exc:
            log.warning("keep-alive database ping failed: %s", exc)


def start() -> list[asyncio.Task]:
    """Start the enabled ping loops on the running event loop; returns their tasks."""
    tasks: list[asyncio.Task] = []
    url = target_url()
    if url is not None:
        interval = get_settings().keepalive_interval_s
        log.info("keep-alive: pinging %s every %.0f s", url, interval)
        tasks.append(asyncio.create_task(ping_forever(url, interval)))
    interval = db_interval()
    if interval > 0:
        log.info("keep-alive: pinging the database every %.0f s", interval)
        tasks.append(asyncio.create_task(ping_db_forever(interval)))
    return tasks


async def stop(tasks: list[asyncio.Task] | None) -> None:
    for task in tasks or []:
        task.cancel()
    for task in tasks or []:
        with suppress(asyncio.CancelledError):
            await task
