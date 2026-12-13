#
# Tests for Enpal Webparser - wallbox_api.py
#
# Wallbox control without the Enpal API runs on the Blazor /wallbox page of
# the box. There is no add-on fallback: a failed action raises
# HomeAssistantError so the UI shows it.
#
# To run: pytest custom_components/enpal_webparser/tests/test_wallbox_api.py
#

import pytest
from unittest.mock import AsyncMock, MagicMock

from homeassistant.exceptions import HomeAssistantError

from custom_components.enpal_webparser.wallbox_api import WallboxApiClient


def _make_client(enpal_base_url="http://192.168.1.50", connected=True):
    client = WallboxApiClient(MagicMock(), enpal_base_url=enpal_base_url)
    blazor = AsyncMock()
    blazor.set_mode = AsyncMock(return_value=True)
    blazor.start_charging = AsyncMock(return_value=True)
    blazor.get_wallbox_data = AsyncMock(
        return_value={"mode": "eco", "status": "connected", "success": True}
    )
    client._blazor_client = blazor
    client._ensure_blazor_client = AsyncMock(return_value=connected)
    return client, blazor


@pytest.mark.asyncio
async def test_control_clicks_the_wallbox_page():
    client, blazor = _make_client()
    assert await client.set_mode_eco() is True
    blazor.set_mode.assert_awaited_once_with("eco")


@pytest.mark.asyncio
async def test_unreachable_page_raises():
    client, blazor = _make_client(connected=False)
    with pytest.raises(HomeAssistantError, match="not reachable"):
        await client.set_mode_solar()
    blazor.set_mode.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_click_raises():
    client, blazor = _make_client()
    blazor.set_mode = AsyncMock(return_value=False)
    with pytest.raises(HomeAssistantError, match="set Full failed"):
        await client.set_mode_full()


@pytest.mark.asyncio
async def test_click_error_raises_with_cause():
    client, blazor = _make_client()
    error = RuntimeError("boom")
    blazor.start_charging = AsyncMock(side_effect=error)
    with pytest.raises(HomeAssistantError, match="boom") as raised:
        await client.start_charging()
    assert raised.value.__cause__ is error


@pytest.mark.asyncio
async def test_without_box_url_there_is_no_control():
    client = WallboxApiClient(MagicMock())
    with pytest.raises(HomeAssistantError):
        await client.start_charging()
    assert await client.get_status() is None


@pytest.mark.asyncio
async def test_status_comes_from_the_wallbox_page():
    client, blazor = _make_client()
    assert await client.get_status() == {
        "mode": "eco", "status": "connected", "success": True,
    }
    client._ensure_blazor_client = AsyncMock(return_value=False)
    assert await client.get_status() is None


@pytest.mark.asyncio
async def test_call_and_refresh_maps_endpoint_and_refreshes():
    """call_and_refresh_sensors maps the action key to an action and refreshes."""
    client, _ = _make_client()
    client.set_mode_eco = AsyncMock(return_value=True)

    hass = client._hass
    hass.services = MagicMock()
    hass.services.async_call = AsyncMock()

    result = await client.call_and_refresh_sensors(
        "/set_eco",
        sensor_entities=["sensor.wallbox_lademodus"],
        wait_time=0,
    )

    assert result is True
    client.set_mode_eco.assert_awaited_once()
    hass.services.async_call.assert_awaited_once()
