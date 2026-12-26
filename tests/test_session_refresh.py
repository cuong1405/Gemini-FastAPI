"""Replay transport churn using real webapi init/close and a synthetic HTTP session."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import gemini_webapi.client as webapi
import pytest
from curl_cffi.requests import Cookies
from gemini_webapi.constants import AccountStatus, Endpoint

from app.services.client import GeminiClientWrapper


def test_refresh_survives_repeated_reconnects(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_PI_TOOLS", "1")
    monkeypatch.setenv("GEMINI_COOKIE_PATH", str(tmp_path))
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr("app.services.client.time", clock)
    now = 0
    posts = []
    rotating = asyncio.Event()
    release = asyncio.Event()

    async def token(base_cookies, **kwargs):
        jar = Cookies(base_cookies)

        async def post(**kwargs):
            assert kwargs["url"] == Endpoint.ROTATE_COOKIES
            posts.append(now)
            rotating.set()
            await release.wait()
            jar.set("__Secure-1PSIDTS", "new", domain=".google.com", secure=True)
            return SimpleNamespace(status_code=200)

        return SimpleNamespace(
            client=SimpleNamespace(cookies=jar, post=post, close=AsyncMock()),
            cookie_source="User",
            access_token="test",
            build_label="",
            session_id="",
            language="en",
            push_id="",
        )

    async def rpc(self):
        self.account_status = AccountStatus.AVAILABLE

    monkeypatch.setattr(webapi, "get_access_token", token)
    monkeypatch.setattr(GeminiClientWrapper, "_init_rpc", rpc)
    monkeypatch.setattr(GeminiClientWrapper, "start_activity_watchdog", AsyncMock())

    async def run():
        nonlocal now
        client = GeminiClientWrapper("test", "__Secure-1PSID=fake; __Secure-1PSIDTS=old")
        for tick in range(0, 600, 15):
            now = tick
            await client.init()
            await asyncio.sleep(0)
            assert client._rotation_due == 600
            await client.close()
        assert not posts
        now = 600
        await client.init()
        await asyncio.wait_for(rotating.wait(), 1)
        close = asyncio.create_task(client.close())
        await asyncio.sleep(0)
        assert not close.done()
        release.set()
        await asyncio.wait_for(close, 1)
        assert posts == [600]
        assert client.cookies.get("__Secure-1PSIDTS") == "new"
        assert client._rotation_due == 1200
        assert '"new"' in next(tmp_path.glob("*.json")).read_text()
        await client.init()
        await asyncio.sleep(0)
        await client.close()
        assert posts == [600]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("status", "delay"), [(200, 600), (401, 600), (429, 600), (503, 60), (None, 60)]
)
def test_no_false_refresh_or_unbounded_retries(monkeypatch, tmp_path, status, delay):
    monkeypatch.setenv("GEMINI_COOKIE_PATH", str(tmp_path))
    client = GeminiClientWrapper("test", "__Secure-1PSID=fake; __Secure-1PSIDTS=old")
    post = AsyncMock(return_value=SimpleNamespace(status_code=status))
    if status is None:
        post.side_effect = TimeoutError
    client.client = SimpleNamespace(cookies=client.cookies, post=post)
    assert asyncio.run(client._rotate_session(600)) == delay
    assert not list(tmp_path.iterdir())
