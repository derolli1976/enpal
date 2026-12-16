#
# Tests for Enpal Webparser - HTTP sessions of the HTML and InfluxDB clients
#
# Inside Home Assistant both clients use its shared session: they must never
# close it, and the InfluxDB token travels with each request instead of
# being a default header of the (shared) session.
#

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.enpal_webparser.api.html_client import EnpalHtmlClient
from custom_components.enpal_webparser.api.influx_client import EnpalInfluxClient

_HTML = """
<div class="card"><h2>Battery</h2><table>
  <tr><th>Name</th><th>Value</th></tr>
  <tr><td>Energy.Battery.Charge.Level</td><td>83 %</td></tr>
</table></div>
"""

_CSV = (
    ",result,table,_start,_stop,_time,_value,_field,_measurement,unit\r\n"
    ",_result,0,2026-01-01T00:00:00Z,2026-01-01T01:00:00Z,"
    "2026-01-01T00:59:00Z,83,Energy.Battery.Charge.Level,battery,Percent\r\n"
)


@pytest_asyncio.fixture
async def box():
    """Box page plus an InfluxDB that only answers with the right token."""
    seen = {"auth": [], "status": 200}

    async def _device_messages(request):
        return web.Response(text=_HTML, content_type="text/html", status=seen["status"])

    async def _health(request):
        return web.json_response({"status": "pass"})

    async def _query(request):
        seen["auth"].append(request.headers.get("Authorization"))
        if request.headers.get("Authorization") != "Token secret":
            return web.Response(status=401)
        return web.Response(text=_CSV, content_type="text/csv")

    app = web.Application()
    app.router.add_get("/deviceMessages", _device_messages)
    app.router.add_get("/health", _health)
    app.router.add_post("/api/v2/query", _query)
    server = TestServer(app)
    await server.start_server()
    yield server, seen
    await server.close()


@pytest_asyncio.fixture
async def shared_session():
    session = aiohttp.ClientSession()
    yield session
    await session.close()


@pytest.mark.asyncio
async def test_html_client_never_closes_the_shared_session(box, shared_session):
    server, _ = box
    client = EnpalHtmlClient(f"http://{server.host}:{server.port}", session=shared_session)
    assert await client.connect()
    result = await client.fetch_data()
    assert result["sensors"]
    await client.close()
    assert not shared_session.closed


@pytest.mark.asyncio
async def test_html_client_raises_a_response_error(box, shared_session):
    server, seen = box
    seen["status"] = 503
    client = EnpalHtmlClient(f"http://{server.host}:{server.port}", session=shared_session)
    await client.connect()
    with pytest.raises(aiohttp.ClientResponseError) as raised:
        await client.fetch_data()
    assert raised.value.status == 503


@pytest.mark.asyncio
async def test_html_client_closes_its_own_session(box):
    server, _ = box
    client = EnpalHtmlClient(f"http://{server.host}:{server.port}")
    assert await client.connect()
    own = client.session
    await client.close()
    assert own.closed


@pytest.mark.asyncio
async def test_influx_client_sends_the_token_per_request(box, shared_session):
    server, seen = box
    client = EnpalInfluxClient(
        f"http://{server.host}", token="secret", org="enpal",
        port=server.port, session=shared_session,
    )
    assert await client.connect()
    result = await client.fetch_data()
    assert result["sensors"]
    assert seen["auth"] and set(seen["auth"]) == {"Token secret"}
    # The shared session itself carries no token.
    assert "Authorization" not in shared_session.headers

    await client.close()
    assert not shared_session.closed
