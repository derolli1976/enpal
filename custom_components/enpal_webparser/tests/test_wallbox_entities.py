#
# Tests for Enpal Webparser - wallbox switch and mode select
#
# A requested state is shown until the wallbox status confirms it, but not
# forever, and a confirmation that arrives during the request is not missed.
#

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.enpal_webparser import select as select_platform
from custom_components.enpal_webparser import switch as switch_platform
from custom_components.enpal_webparser.const import WALLBOX_PENDING_TIMEOUT

STATUS = "sensor.wallbox_status"
MODE = "sensor.wallbox_lademodus"


class _States:
    def __init__(self, values):
        self.values = dict(values)

    def get(self, entity_id):
        value = self.values.get(entity_id)
        return SimpleNamespace(state=value) if value is not None else None


class _Registry:
    """Entity registry stub: unique id -> entity id of renamed entities."""

    def __init__(self, entity_ids):
        self.entity_ids = dict(entity_ids)

    def async_get_entity_id(self, domain, platform, unique_id):
        return self.entity_ids.get(unique_id)


class _Hass:
    """Hashable hass stub (er.async_get caches per hass object)."""

    def __init__(self, values, entity_ids):
        self.states = _States(values)
        self.data = {er.DATA_REGISTRY: _Registry(entity_ids)}


def _hass(values, entity_ids=()):
    return _Hass(values, entity_ids)


@pytest.fixture
def clock(monkeypatch):
    now = {"t": 1000.0}
    fake_time = SimpleNamespace(monotonic=lambda: now["t"])
    monkeypatch.setattr(switch_platform, "time", fake_time)
    monkeypatch.setattr(select_platform, "time", fake_time)
    return now


def _switch(hass, api, interval=60):
    switch = switch_platform.EnpalWallboxSwitch(hass, api, interval)
    switch.async_write_ha_state = Mock()
    return switch


def _select(hass, api):
    select = select_platform.EnpalWallboxModeSelect(hass, api)
    select.async_write_ha_state = Mock()
    return select


@pytest.mark.asyncio
async def test_switch_confirmation_during_the_call_is_not_missed(clock):
    hass = _hass({STATUS: "connected"})
    api = SimpleNamespace()
    switch = _switch(hass, api)

    async def _start(action, sensor_entities):
        # The status refresh at the end of the call already shows charging.
        hass.states.values[STATUS] = "charging"
        await switch.async_update()
        return True

    api.call_and_refresh_sensors = _start
    await switch.async_turn_on()
    assert switch.is_on is True

    hass.states.values[STATUS] = "connected"  # charging ended later
    await switch.async_update()
    assert switch.is_on is False


@pytest.mark.asyncio
async def test_switch_and_select_follow_renamed_sensors(clock):
    hass = _hass(
        {"sensor.carport_status": "charging", "sensor.carport_mode": "solar"},
        {"wallbox_status": "sensor.carport_status", "wallbox_mode": "sensor.carport_mode"},
    )
    api = SimpleNamespace(call_and_refresh_sensors=AsyncMock(return_value=True))
    switch = _switch(hass, api)
    select = _select(hass, api)
    await switch.async_update()
    await select.async_update()
    assert switch.is_on is True
    assert select.current_option == "Solar"

    await switch.async_turn_off()
    refreshed = api.call_and_refresh_sensors.await_args.kwargs["sensor_entities"]
    assert refreshed == ["sensor.carport_status", "sensor.carport_mode"]


@pytest.mark.asyncio
async def test_switch_drops_an_unconfirmed_request(clock, caplog):
    hass = _hass({STATUS: "connected"})
    api = SimpleNamespace(call_and_refresh_sensors=AsyncMock(return_value=True))
    switch = _switch(hass, api)

    await switch.async_turn_on()  # accepted, but no car plugged in
    await switch.async_update()
    assert switch.is_on is True

    clock["t"] += WALLBOX_PENDING_TIMEOUT + 1
    await switch.async_update()
    assert switch.is_on is False
    assert "did not confirm charging start" in caplog.text


@pytest.mark.asyncio
async def test_switch_waits_two_intervals_with_slow_polling(clock):
    """With a 300 s interval the status may only arrive with the next poll."""
    hass = _hass({STATUS: "connected"})
    api = SimpleNamespace(call_and_refresh_sensors=AsyncMock(return_value=True))
    switch = _switch(hass, api, interval=300)

    await switch.async_turn_on()
    clock["t"] += 200
    await switch.async_update()
    assert switch.is_on is True  # still waiting for the next poll

    clock["t"] += 401
    await switch.async_update()
    assert switch.is_on is False


@pytest.mark.asyncio
async def test_switch_failed_request_keeps_the_actual_state(clock):
    hass = _hass({STATUS: "connected"})
    api = SimpleNamespace(
        call_and_refresh_sensors=AsyncMock(side_effect=HomeAssistantError("boom"))
    )
    switch = _switch(hass, api)
    await switch.async_update()

    with pytest.raises(HomeAssistantError):
        await switch.async_turn_on()
    assert switch.is_on is False


@pytest.mark.asyncio
async def test_select_drops_an_unconfirmed_mode(clock, caplog):
    hass = _hass({MODE: "eco"})
    api = SimpleNamespace(call_and_refresh_sensors=AsyncMock(return_value=True))
    select = _select(hass, api)
    await select.async_update()
    assert select.current_option == "Eco"

    await select.async_select_option("Solar")
    await select.async_update()
    assert select.current_option == "Solar"

    clock["t"] += WALLBOX_PENDING_TIMEOUT + 1
    await select.async_update()
    assert select.current_option == "Eco"
    assert "did not change to Solar" in caplog.text


@pytest.mark.asyncio
async def test_select_confirmed_mode_stays(clock):
    hass = _hass({MODE: "eco"})
    api = SimpleNamespace(call_and_refresh_sensors=AsyncMock(return_value=True))
    select = _select(hass, api)
    await select.async_update()

    await select.async_select_option("Solar")
    hass.states.values[MODE] = "solar"
    await select.async_update()
    clock["t"] += WALLBOX_PENDING_TIMEOUT + 1
    await select.async_update()
    assert select.current_option == "Solar"
