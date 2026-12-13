#
# Tests for Enpal Webparser - connect timeouts of the Blazor clients
#
# A box that accepts the connection but never answers must not block the
# setup, a poll or a wallbox click: the whole connect sequence is limited.
#

import asyncio
import time

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.enpal_webparser.api.wallbox_client import WallboxBlazorClient
from custom_components.enpal_webparser.api.websocket_client import EnpalWebSocketClient


@pytest_asyncio.fixture
async def silent_box():
    """Box whose pages accept the request but never answer."""
    release = asyncio.Event()

    async def _hang(request):
        await release.wait()
        return web.Response(text="too late")

    app = web.Application()
    app.router.add_get("/deviceMessages", _hang)
    app.router.add_get("/wallbox", _hang)
    server = TestServer(app)
    await server.start_server()
    yield f"http://{server.host}:{server.port}"
    release.set()  # let the hanging handlers finish so the server can stop
    await server.close()


@pytest.mark.asyncio
async def test_websocket_connect_gives_up_on_a_silent_box(silent_box, caplog):
    client = EnpalWebSocketClient(silent_box)
    client._CONNECT_TIMEOUT = 0.2

    started = time.monotonic()
    assert await client.connect() is False
    assert time.monotonic() - started < 5
    assert not client.is_connected()
    assert client.session is None
    assert "No answer from" in caplog.text


@pytest.mark.asyncio
async def test_wallbox_connect_gives_up_on_a_silent_box(silent_box, caplog):
    client = WallboxBlazorClient(silent_box)
    client._CONNECT_TIMEOUT = 0.2

    started = time.monotonic()
    assert await client.connect() is False
    assert time.monotonic() - started < 5
    assert not client.is_connected()
    assert client.session is None
    assert "No answer from" in caplog.text
