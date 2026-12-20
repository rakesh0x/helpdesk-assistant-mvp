"""Keep-alive pinger: no network, a fake HTTP transport."""
import asyncio

import httpx

import keepalive
from config import get_settings


def test_off_unless_a_url_is_known(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    assert keepalive.target_url() is None


def test_uses_render_external_url(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://helpdesk-api-x.onrender.com/")
    assert keepalive.target_url() == "https://helpdesk-api-x.onrender.com/health"


def test_explicit_url_wins_and_zero_interval_disables(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://a.onrender.com")
    monkeypatch.setattr(get_settings(), "keepalive_url", "https://b.example.com")
    assert keepalive.target_url() == "https://b.example.com/health"
    monkeypatch.setattr(get_settings(), "keepalive_interval_s", 0)
    assert keepalive.target_url() is None


def test_db_ping_is_off_outside_render(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setattr(get_settings(), "keepalive_url", "")
    assert keepalive.db_interval() == 0


def test_db_ping_interval_comes_from_settings(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://helpdesk-api-x.onrender.com")
    monkeypatch.setattr(get_settings(), "keepalive_db_interval_s", 240)
    assert keepalive.db_interval() == 240
    monkeypatch.setattr(get_settings(), "keepalive_db_interval_s", 0)
    assert keepalive.db_interval() == 0


def test_pings_repeatedly_and_survives_failures(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 2:
            raise httpx.ConnectError("blip")          # one failed ping must not stop the loop
        return httpx.Response(200, json={"status": "ok"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(keepalive.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))

    async def run():
        task = asyncio.create_task(keepalive.ping_forever("https://svc.onrender.com/health", 0.01))
        while len(seen) < 4:
            await asyncio.sleep(0.01)
        await keepalive.stop([task])
        assert task.cancelled()

    asyncio.run(run())
    assert set(seen) == {"https://svc.onrender.com/health"}


def test_db_ping_repeats_and_survives_failures(monkeypatch):
    calls = []

    def ping():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("blip")          # one failed ping must not stop the loop

    monkeypatch.setattr(keepalive.db, "ping", ping)

    async def run():
        task = asyncio.create_task(keepalive.ping_db_forever(0.01))
        while len(calls) < 4:
            await asyncio.sleep(0.01)
        await keepalive.stop([task])
        assert task.cancelled()

    asyncio.run(run())
    assert len(calls) >= 4


def test_start_returns_no_tasks_when_off(monkeypatch):
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    monkeypatch.setattr(get_settings(), "keepalive_url", "")

    async def run():
        assert keepalive.start() == []
        await keepalive.stop([])

    asyncio.run(run())
