"""Keep a Render free-plan instance awake by pinging its own public /health URL.

Render spins a free web service down after 15 minutes without inbound traffic. A request to the
service's public URL goes through Render's proxy, so it counts as traffic even when the service
sends it to itself. Render sets RENDER_EXTERNAL_URL on every web service, so this needs no
configuration there and does nothing anywhere else (local runs, tests).

/health does not touch the database, so the Neon database can still scale to zero when idle.
"""
from __future__ import annotations

import asyncio
import logging
import os

import httpx

from config import get_settings

log = logging.getLogger("helpdesk.keepalive")


def target_url() -> str | None:
    """The URL to ping, or None when keep-alive is off (not on Render, or interval set to 0)."""
    s = get_settings()
    base = s.keepalive_url or os.environ.get("RENDER_EXTERNAL_URL", "")
    if not base or s.keepalive_interval_s <= 0:
        return None
    return base.rstrip("/") + "/health"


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


def start() -> asyncio.Task | None:
    """Start the ping loop on the running event loop; returns the task, or None when off."""
    url = target_url()
    if url is None:
        return None
    interval = get_settings().keepalive_interval_s
    log.info("keep-alive: pinging %s every %.0f s", url, interval)
    return asyncio.create_task(ping_forever(url, interval))


async def stop(task: asyncio.Task | None) -> None:
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
