# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: test_discovery.py
#
# Description:
#   Tests for the network discovery functionality.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# To run: pytest custom_components/enpal_webparser/tests/test_discovery.py
#

import ipaddress
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from custom_components.enpal_webparser import discovery
from custom_components.enpal_webparser.discovery import (
    async_get_local_subnets,
    check_enpal_device,
)


def _adapter(name, *addresses, enabled=True):
    return {
        "name": name, "enabled": enabled, "auto": enabled, "default": False,
        "index": None, "ipv6": [],
        "ipv4": [{"address": a, "network_prefix": p} for a, p in addresses],
    }


@pytest.mark.asyncio
async def test_subnets_come_from_home_assistant_network_adapters(monkeypatch):
    adapters = [
        _adapter("lo", ("127.0.0.1", 8)),
        _adapter("eth0", ("192.168.178.20", 24)),
        _adapter("docker0", ("172.17.0.1", 16)),
        _adapter("wlan0", ("192.168.2.5", 24), enabled=False),
        _adapter("eth0:1", ("192.168.178.21", 24)),  # same network again
    ]
    monkeypatch.setattr(discovery.network, "async_get_adapters", AsyncMock(return_value=adapters))

    subnets = await async_get_local_subnets(MagicMock())
    assert subnets == [
        ipaddress.IPv4Network("192.168.178.0/24"),
        ipaddress.IPv4Network("192.168.2.0/24"),
    ]


@pytest.mark.asyncio
async def test_subnets_fall_back_without_a_home_network(monkeypatch):
    adapters = [_adapter("lo", ("127.0.0.1", 8)), _adapter("eth0", ("10.0.0.5", 8))]
    monkeypatch.setattr(discovery.network, "async_get_adapters", AsyncMock(return_value=adapters))

    assert await async_get_local_subnets(MagicMock()) == [
        ipaddress.IPv4Network("192.168.1.0/24")
    ]


@pytest.mark.asyncio
async def test_check_enpal_device_valid():
    """Test checking a valid Enpal device."""
    # Mock Home Assistant and HTTP session
    hass = MagicMock()
    
    # Mock HTML response with Enpal markers (updated to match actual Enpal device HTML)
    mock_response = MagicMock()
    mock_response.status = 200
    # Use AsyncMock for the async text() method
    mock_response.text = AsyncMock(
        return_value='<html><h1 class="m-3">Device Messages</h1><div class="card"><h2>Inverter</h2><table></table></div></html>'
    )
    
    # Properly mock the async context manager
    mock_session = MagicMock()
    mock_get = MagicMock()
    mock_get.__aenter__ = AsyncMock(return_value=mock_response)
    mock_get.__aexit__ = AsyncMock(return_value=None)
    mock_session.get = MagicMock(return_value=mock_get)
    
    with patch('custom_components.enpal_webparser.discovery.async_get_clientsession', return_value=mock_session):
        result = await check_enpal_device(hass, "192.168.178.178")
        
        assert result == "http://192.168.178.178/deviceMessages"


@pytest.mark.asyncio
async def test_check_enpal_device_invalid():
    """Test checking an invalid device (no Enpal markers)."""
    hass = MagicMock()
    
    mock_response = MagicMock()
    mock_response.status = 200
    mock_response.text = MagicMock(return_value='<html><body>Not an Enpal device</body></html>')
    
    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_response)
    mock_session.get.return_value.__aenter__ = MagicMock(return_value=mock_response)
    mock_session.get.return_value.__aexit__ = MagicMock(return_value=None)
    
    with patch('custom_components.enpal_webparser.discovery.async_get_clientsession', return_value=mock_session):
        result = await check_enpal_device(hass, "192.168.1.1")
        
        assert result is None


@pytest.mark.asyncio
async def test_check_enpal_device_not_reachable():
    """Test checking a device that's not reachable."""
    hass = MagicMock()
    
    mock_session = MagicMock()
    mock_session.get = MagicMock(side_effect=Exception("Connection refused"))
    
    with patch('custom_components.enpal_webparser.discovery.async_get_clientsession', return_value=mock_session):
        result = await check_enpal_device(hass, "192.168.1.1")
        
        assert result is None


# ---------------------------------------------------------------------------
# Enpal API status endpoint as second marker
# ---------------------------------------------------------------------------

async def _serve(routes):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    app = web.Application()
    for path, handler in routes.items():
        app.router.add_get(path, handler)
    server = TestServer(app)
    await server.start_server()
    return server


async def _check_against(routes):
    import aiohttp

    server = await _serve(routes)
    try:
        async with aiohttp.ClientSession() as session:
            with patch('custom_components.enpal_webparser.discovery.async_get_clientsession',
                       return_value=session):
                host = f"{server.host}:{server.port}"
                return host, await check_enpal_device(MagicMock(), host)
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_check_enpal_device_by_psk_status_only():
    from aiohttp import web

    async def _status(request):
        return web.Response(text="0")

    host, result = await _check_against({"/api/psk/status": _status})
    assert result == f"http://{host}/deviceMessages"


@pytest.mark.asyncio
async def test_check_enpal_device_by_psk_status_object():
    from aiohttp import web

    async def _status(request):
        return web.json_response({"smartEnergyManagerVersion": "9.1.0",
                                  "customIntegrationInterfaceVersion": "0.2.0",
                                  "enrolmentFor": 0, "pskConfigured": False})

    async def _other_json(request):
        return web.json_response({"status": "ok"})

    host, result = await _check_against({"/api/psk/status": _status})
    assert result == f"http://{host}/deviceMessages"
    _, result = await _check_against({"/api/psk/status": _other_json})
    assert result is None


@pytest.mark.asyncio
async def test_check_enpal_device_ignores_other_numeric_pages():
    from aiohttp import web

    async def _html(request):
        return web.Response(text="<html>router</html>")

    async def _big_number(request):
        return web.Response(text="123456")

    _, result = await _check_against({"/api/psk/status": _html})
    assert result is None
    _, result = await _check_against({"/api/psk/status": _big_number})
    assert result is None


@pytest.mark.asyncio
async def test_check_enpal_device_prefers_device_messages():
    from aiohttp import web

    calls = []

    async def _device_messages(request):
        calls.append("deviceMessages")
        return web.Response(text='<h1 class="m-3">Device Messages</h1>', content_type="text/html")

    async def _status(request):
        calls.append("status")
        return web.Response(text="0")

    host, result = await _check_against({"/deviceMessages": _device_messages,
                                         "/api/psk/status": _status})
    assert result == f"http://{host}/deviceMessages"
    assert calls == ["deviceMessages"]
