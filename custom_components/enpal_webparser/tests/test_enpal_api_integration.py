#
# Tests for Enpal Webparser - Enpal API wallbox control, key tracking and
# diagnostics.
#
# Wallbox control runs against the in-process mock box; Home Assistant is
# replaced by a small stand-in that runs background tasks on the loop.
#
# To run: pytest custom_components/enpal_webparser/tests/test_enpal_api_integration.py
#

import asyncio
import contextlib
import logging
from unittest.mock import MagicMock

import aiohttp
import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.enpal_webparser.api.enpal_api_client import (
    EnpalLocalApiClient,
    RateLimiter,
)
from custom_components.enpal_webparser.diagnostics import (
    TO_REDACT,
    async_get_config_entry_diagnostics,
)
from custom_components.enpal_webparser.enpal_api_keys import diff_keys, make_key_tracker
from custom_components.enpal_webparser.runtime import EnpalRuntimeData
from custom_components.enpal_webparser.wallbox_api import EnpalApiWallboxClient

from .enpal_api_mock import MockEnpalBox, make_value

PSK = bytes(range(32))

VALUES = [
    make_value("Status.Wallbox.Connector.1", "Available", device_type="wallbox"),
    make_value("Mode.Charge.Connector.1", "Solar", device_type="wallbox"),
    make_value("Power.DC.Total", 1000, "W", "inverter"),
    make_value("SerialNumber.Battery", "SECRET-SERIAL-123", device_type="battery"),
]


def _hass():
    hass = MagicMock()
    tasks = []

    def _background(coro, name):
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    hass.async_create_background_task = _background
    hass.tasks = tasks
    return hass


@contextlib.asynccontextmanager
async def _wallbox(**wallbox_kwargs):
    box = MockEnpalBox(values=list(VALUES), psk=PSK, rate_limit=100)
    await box.start()
    session = aiohttp.ClientSession()
    client = EnpalLocalApiClient(session, box.url, PSK, settle_time=0.05,
                                 snapshot_timeout=2, backoff=(0.05,), request_timeout=1,
                                 rate_limiter=RateLimiter(100, 1.0), heartbeat=None)
    await client.connect()
    hass = _hass()
    options = dict(verify_timeout=2, verify_interval=0.02)
    options.update(wallbox_kwargs)
    wallbox = EnpalApiWallboxClient(hass, client, **options)
    try:
        yield box, client, wallbox, hass
    finally:
        for task in hass.tasks:
            task.cancel()
        await client.close()
        await session.close()
        await box.close()


# ---------------------------------------------------------------------------
# Wallbox
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("method, api_mode", [
    ("set_mode_eco", "eco"),
    ("set_mode_solar", "solar"),
    ("set_mode_full", "fast"),
    ("set_mode_smart", "smart"),
])
async def test_set_mode_uses_api_names(method, api_mode):
    async with _wallbox() as (box, client, wallbox, hass):
        assert await getattr(wallbox, method)() is True
        assert box.charge_mode == api_mode
        # The change shows up in the stream and the follow-up check passes.
        assert await hass.tasks[-1] is True


@pytest.mark.asyncio
async def test_start_and_stop_charging():
    async with _wallbox() as (box, client, wallbox, hass):
        assert await wallbox.start_charging() is True
        assert await hass.tasks[-1] is True
        assert await wallbox.stop_charging() is True
        assert await hass.tasks[-1] is True
        types = [m["type"] for m in box.received]
        assert "startChargingRequest" in types and "stopChargingRequest" in types


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["unavailable", "failed"])
async def test_wallbox_error_raises_home_assistant_error(code, caplog):
    async with _wallbox() as (box, client, wallbox, hass):
        box.wallbox_error = {"code": code, "message": "Mock says no."}
        with caplog.at_level(logging.WARNING):
            with pytest.raises(HomeAssistantError) as err:
                await wallbox.set_mode_eco()
        assert code in str(err.value)
        assert "rejected" in caplog.text
        assert hass.tasks == []


@pytest.mark.asyncio
async def test_warns_when_change_is_not_streamed(caplog):
    async with _wallbox(verify_timeout=0.2) as (box, client, wallbox, hass):
        box.reflect_wallbox_changes = False
        with caplog.at_level(logging.WARNING):
            assert await wallbox.set_mode_smart() is True
            assert await hass.tasks[-1] is False
        assert "does not show smart" in caplog.text


@pytest.mark.asyncio
async def test_newer_action_replaces_the_check_and_close_stops_it():
    async with _wallbox(verify_timeout=5) as (box, client, wallbox, hass):
        box.reflect_wallbox_changes = False  # the mode stays "solar": checks pending
        await wallbox.set_mode_smart()
        first = hass.tasks[-1]
        await wallbox.set_mode_eco()
        second = hass.tasks[-1]
        await asyncio.gather(first, return_exceptions=True)
        assert first.cancelled()
        assert not second.done()

        await wallbox.close()
        await asyncio.gather(second, return_exceptions=True)
        assert second.cancelled()
        assert client.is_connected()


@pytest.mark.asyncio
async def test_disconnected_raises_home_assistant_error():
    async with _wallbox() as (box, client, wallbox, hass):
        await client.close()
        with pytest.raises(HomeAssistantError):
            await wallbox.start_charging()


@pytest.mark.asyncio
async def test_get_status_reports_mode_and_status():
    async with _wallbox() as (box, client, wallbox, hass):
        assert await wallbox.get_status() == {
            "success": True, "mode": "solar", "status": "available",
        }
        box.wallbox_error = {"code": "unavailable"}
        assert await wallbox.get_status() is None


@pytest.mark.asyncio
async def test_close_keeps_shared_session():
    async with _wallbox() as (box, client, wallbox, hass):
        await wallbox.close()
        assert client.is_connected()


# ---------------------------------------------------------------------------
# Key tracking
# ---------------------------------------------------------------------------

def test_diff_keys():
    assert diff_keys(None, ["A.B"]) == ([], [])
    assert diff_keys(["A.B", "C.D"], ["C.D", "E.F"]) == (["E.F"], ["A.B"])
    assert diff_keys(["A.B"], ["A.B"]) == ([], [])


@pytest.mark.asyncio
async def test_key_tracker_logs_changes(monkeypatch, caplog):
    stored = {}

    class _Store:
        def __init__(self, hass, version, key):
            self.key = key

        async def async_load(self):
            return stored.get(self.key)

        async def async_save(self, data):
            stored[self.key] = data

    monkeypatch.setattr("custom_components.enpal_webparser.enpal_api_keys.Store", _Store)
    tracker = make_key_tracker(MagicMock(), "entry1")

    with caplog.at_level(logging.INFO):
        await tracker([{"key": "A.B", "deviceType": "inverter"}, {"key": "C.D"}])
    assert "offers 2 value keys" in caplog.text
    saved = stored["enpal_webparser.enpal_api_keys.entry1"]
    assert saved["keys"] == ["A.B", "C.D"]
    assert saved["device_types"]["A.B"] == "inverter"

    caplog.clear()
    with caplog.at_level(logging.INFO):
        await tracker([{"key": "C.D"}, {"key": "E.F"}])
    assert "New value keys since last start: E.F" in caplog.text
    assert "no longer offered: A.B" in caplog.text


# ---------------------------------------------------------------------------
# Diagnostics: never the PSK
# ---------------------------------------------------------------------------

def _diag_entry(name, runtime_data=None):
    entry = MagicMock()
    entry.entry_id = name
    entry.title = name
    entry.data = {}
    entry.options = {}
    if runtime_data is None:
        del entry.runtime_data  # not loaded: Home Assistant removed it
    else:
        entry.runtime_data = runtime_data
    return entry


@pytest.mark.asyncio
async def test_diagnostics_show_the_sensors_of_their_own_entry():
    """Two boxes: each entry reports its own coordinator, not the last one set up."""
    def _runtime(name):
        coordinator = MagicMock()
        coordinator.data = [{"name": f"{name} sensor"}]
        return EnpalRuntimeData(platforms=["sensor"], coordinator=coordinator)

    hass = MagicMock()
    first = _diag_entry("first", _runtime("first"))
    _diag_entry("second", _runtime("second"))
    result = await async_get_config_entry_diagnostics(hass, first)
    assert result["sensors"] == ["first sensor"]


@pytest.mark.asyncio
async def test_diagnostics_of_an_entry_that_is_not_loaded():
    result = await async_get_config_entry_diagnostics(MagicMock(), _diag_entry("idle"))
    assert set(result) == {"entry"}


@pytest.mark.asyncio
async def test_diagnostics_redact_psk_and_values():
    async with _wallbox() as (box, client, wallbox, hass):
        entry = MagicMock()
        entry.entry_id = "entry1"
        entry.title = "Enpal Box"
        entry.data = {"use_options_flow": True, "psk": PSK.hex()}
        entry.options = {"data_source": "enpal_api", "influx_token": "secret-token",
                         "url": "http://192.168.1.50/deviceMessages"}
        entry.runtime_data = EnpalRuntimeData(platforms=["sensor"], api_client=client)

        result = await async_get_config_entry_diagnostics(hass, entry)
        text = repr(result)
        assert PSK.hex() not in text
        assert PSK.hex().upper() not in text
        assert "secret-token" not in text
        assert "SECRET-SERIAL-123" not in text
        assert result["entry"]["data"]["psk"] == "**REDACTED**"
        api = result["enpal_api"]
        assert api["connected"] is True
        assert api["values"]["Power.DC.Total"]["unit"] == "W"
        assert {"psk", "influx_token"} <= TO_REDACT


@pytest.mark.asyncio
async def test_select_resets_pending_option_when_box_rejects():
    from unittest.mock import AsyncMock

    from custom_components.enpal_webparser.select import EnpalWallboxModeSelect

    client = MagicMock()
    client.call_and_refresh_sensors = AsyncMock(side_effect=HomeAssistantError("rejected"))
    select = EnpalWallboxModeSelect(MagicMock(), client)
    select.async_write_ha_state = MagicMock()
    select._current_option = "Solar"

    with pytest.raises(HomeAssistantError):
        await select.async_select_option("Eco")
    assert select._pending_change is None
    assert select.current_option == "Solar"
