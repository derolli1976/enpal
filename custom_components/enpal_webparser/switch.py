# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: switch.py
#
# Description:
#   Home Assistant switch platform for Enpal wallbox control.
#   Allows toggling wallbox charging via Home Assistant and triggers status updates.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# See README.md for setup and usage instructions.
#

import logging
import time

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .const import DEFAULT_INTERVAL, wallbox_pending_timeout
from .devices import GROUP_WALLBOX, EnpalDeviceEntity
from .wallbox_api import (
    WALLBOX_MODE_UNIQUE_ID,
    WALLBOX_STATUS_UNIQUE_ID,
    WallboxApiClient,
    wallbox_sensor_entity_id,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    if not config_entry.options.get("use_wallbox", False):
        return

    # Use shared wallbox client from entry data
    api_client = config_entry.runtime_data.wallbox_client
    if api_client is None:
        _LOGGER.error("[Enpal] No wallbox client available, skipping switch setup")
        return

    interval = config_entry.options.get("interval", DEFAULT_INTERVAL)
    async_add_entities([EnpalWallboxSwitch(hass, api_client, interval)], True)


class EnpalWallboxSwitch(EnpalDeviceEntity, SwitchEntity):
    _enpal_group = GROUP_WALLBOX

    def __init__(self, hass, api_client: WallboxApiClient, interval: int = DEFAULT_INTERVAL):
        """Initialize the wallbox switch.
        
        Args:
            hass: Home Assistant instance
            api_client: Wallbox API client instance
            interval: Polling interval of the entry in seconds
        """
        self._hass = hass
        self._api_client = api_client
        self._attr_translation_key = "charging"
        self._attr_unique_id = "enpal_wallbox_charging_switch"
        # Entity id as before 4.0.0 ("Wallbox Charging").
        self.entity_id = "switch.wallbox_charging"
        self._is_on = False
        self._pending_state = None
        self._pending_since = 0.0
        self._pending_timeout = wallbox_pending_timeout(interval)

    @property
    def is_on(self):
        if self._pending_state is not None:
            return self._pending_state
        return self._is_on if self._is_on is not None else False

    async def async_added_to_hass(self):
        """Automatisch aufgerufen, wenn die Entität registriert wird."""
        self.async_on_remove(async_track_state_change_event(
            self._hass,
            wallbox_sensor_entity_id(self._hass, WALLBOX_STATUS_UNIQUE_ID),
            self._handle_wallbox_status_change
        ))
        await self.async_update()

    async def _handle_wallbox_status_change(self, event):
        """Reagiere auf Änderungen des sensor.wallbox_status."""
        _LOGGER.debug("Detected state change for wallbox_status: %s", event.data)
        await self.async_update()
        self.async_write_ha_state()

    def _set_pending(self, state: bool) -> None:
        self._pending_state = state
        self._pending_since = time.monotonic()

    def _expire_pending(self) -> None:
        """Drop a requested state the wallbox status did not confirm in time.

        E.g. "start" accepted, but no car plugged in: the switch would
        otherwise show ON until the next charge. Home Assistant polls the
        switch, so this runs at least every 30 seconds.
        """
        if (self._pending_state is not None
                and time.monotonic() - self._pending_since > self._pending_timeout):
            _LOGGER.warning(
                "[Enpal] The wallbox status did not confirm charging %s within %d s",
                "start" if self._pending_state else "stop", self._pending_timeout,
            )
            self._pending_state = None

    async def async_update(self):
        self._expire_pending()
        status_entity = self._hass.states.get(
            wallbox_sensor_entity_id(self._hass, WALLBOX_STATUS_UNIQUE_ID)
        )
        if not status_entity or status_entity.state in ("unavailable", "unknown", None):
            # Expected during startup: the switch platform is set up before the
            # sensor platform has created sensor.wallbox_status (the WebSocket
            # connection can take several seconds).  The state-change listener
            # re-runs this update once the sensor appears, so this is transient.
            _LOGGER.debug("sensor.wallbox_status not found or unavailable yet")
            self._is_on = False  
            return

        status = status_entity.state.lower()
        new_state = status == "charging"

        if self._pending_state is not None:
            if self._pending_state == new_state:
                _LOGGER.debug("Wallbox switch state confirmed by sensor: %s", status)
                self._is_on = new_state
                self._pending_state = None
            else:
                _LOGGER.debug("Wallbox switch state pending: requested=%s, sensor=%s", self._pending_state, new_state)
        else:
            self._is_on = new_state

    async def async_turn_on(self, **kwargs):
        """Turn on the wallbox charging."""
        await self._async_request(True, "/start")

    async def async_turn_off(self, **kwargs):
        """Turn off the wallbox charging."""
        await self._async_request(False, "/stop")

    async def _async_request(self, state: bool, action: str) -> None:
        # Pending before the call: the status refresh at its end can already
        # confirm the new state. Set afterwards, a confirmation that arrived
        # during the call was missed and the switch kept the requested state.
        self._set_pending(state)
        self.async_write_ha_state()
        try:
            success = await self._api_client.call_and_refresh_sensors(
                action,
                sensor_entities=[
                    wallbox_sensor_entity_id(self._hass, WALLBOX_STATUS_UNIQUE_ID),
                    wallbox_sensor_entity_id(self._hass, WALLBOX_MODE_UNIQUE_ID),
                ]
            )
        except HomeAssistantError:
            self._pending_state = None
            self.async_write_ha_state()
            raise
        if not success:
            self._pending_state = None
            self.async_write_ha_state()
