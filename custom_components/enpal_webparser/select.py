# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: select.py
#
# Description:
#   Home Assistant select platform for Enpal wallbox mode selection.
#   Allows users to change charging modes (e.g. eco, solar, full) directly from Home Assistant.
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

from homeassistant.components.select import SelectEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    DEFAULT_INTERVAL,
    WALLBOX_LEGACY_MODE_MAP,
    WALLBOX_MODE_MAP,
    wallbox_pending_timeout,
)
from .devices import GROUP_WALLBOX, EnpalDeviceEntity
from .wallbox_api import WALLBOX_MODE_UNIQUE_ID, WallboxApiClient, wallbox_sensor_entity_id

_LOGGER = logging.getLogger(__name__)

# UI → API
REVERSE_MODE_MAP = {v.lower(): k for k, v in WALLBOX_MODE_MAP.items()}


async def async_setup_entry(hass, config_entry, async_add_entities):
    if not config_entry.options.get("use_wallbox", False):
        return

    # Use shared wallbox client from entry data
    api_client = config_entry.runtime_data.wallbox_client
    if api_client is None:
        _LOGGER.error("[Enpal] No wallbox client available, skipping select setup")
        return

    interval = config_entry.options.get("interval", DEFAULT_INTERVAL)
    async_add_entities([EnpalWallboxModeSelect(hass, api_client, interval)], True)


class EnpalWallboxModeSelect(EnpalDeviceEntity, SelectEntity):
    _enpal_group = GROUP_WALLBOX

    def __init__(self, hass, api_client: WallboxApiClient, interval: int = DEFAULT_INTERVAL):
        """Initialize the wallbox mode selector.
        
        Args:
            hass: Home Assistant instance
            api_client: Wallbox API client instance
            interval: Polling interval of the entry in seconds
        """
        self._hass = hass
        self._api_client = api_client
        # "Mode", not "Charging mode": that is the name of the mode sensor
        # on the same device.
        self._attr_translation_key = "mode"
        self._attr_unique_id = "enpal_wallbox_mode_select"
        # Entity id as before 4.0.0 ("Wallbox Mode").
        self.entity_id = "select.wallbox_mode"
        self._attr_options = list(WALLBOX_MODE_MAP.values())
        self._current_option = None
        self._pending_change = None
        self._pending_since = 0.0
        self._pending_timeout = wallbox_pending_timeout(interval)

    async def async_added_to_hass(self):
        """Register state change listener when entity is added."""
        self.async_on_remove(async_track_state_change_event(
            self._hass,
            wallbox_sensor_entity_id(self._hass, WALLBOX_MODE_UNIQUE_ID),
            self._handle_mode_change
        ))
        await self.async_update()

    async def _handle_mode_change(self, event):
        """React to sensor.wallbox_lademodus state changes."""
        _LOGGER.debug("[Enpal] Detected state change for wallbox_lademodus: %s", event.data)
        await self.async_update()
        self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
       return self._pending_change or self._current_option or "Nicht verfügbar"

    def _expire_pending(self) -> None:
        """Drop a requested mode the wallbox did not confirm in time.

        Home Assistant polls the select, so this runs at least every 30 s.
        """
        if (self._pending_change is not None
                and time.monotonic() - self._pending_since > self._pending_timeout):
            _LOGGER.warning(
                "[Enpal] The wallbox mode did not change to %s within %d s",
                self._pending_change, self._pending_timeout,
            )
            self._pending_change = None

    async def async_update(self):
        self._expire_pending()
        mode_entity = self._hass.states.get(
            wallbox_sensor_entity_id(self._hass, WALLBOX_MODE_UNIQUE_ID)
        )
        if not mode_entity or mode_entity.state in ("unavailable", "unknown", None):
            # Expected during startup: the select platform is set up before the
            # sensor platform has created sensor.wallbox_lademodus (the WebSocket
            # connection can take several seconds).  The state-change listener
            # re-runs this update once the sensor appears, so this is transient.
            _LOGGER.debug("sensor.wallbox_lademodus not found or unavailable yet")
            self._current_option = None
            return

        mode = mode_entity.state.lower()
        mode = WALLBOX_LEGACY_MODE_MAP.get(mode, mode)
        new_option = WALLBOX_MODE_MAP.get(mode)

        if not new_option:
            _LOGGER.warning("Unknown wallbox mode from sensor: %s", mode)
            return

        if self._pending_change:
            if self._pending_change == new_option:
                _LOGGER.debug("Pending wallbox mode %s confirmed by sensor.", new_option)
                self._current_option = new_option
                self._pending_change = None
            else:
                _LOGGER.debug(
                    "Wallbox mode change pending: %s (sensor reports %s)",
                    self._pending_change,
                    new_option,
                )
        else:
            self._current_option = new_option

    async def async_select_option(self, option: str):
        """Handle mode selection."""
        key = REVERSE_MODE_MAP.get(option.lower())
        if not key:
            _LOGGER.warning("[Enpal] Unknown selected option: %s", option)
            return
        
        self._pending_change = option
        self._pending_since = time.monotonic()
        self.async_write_ha_state()

        # Call API and refresh sensors. The clients raise when the change
        # fails; do not keep showing the rejected option.
        try:
            success = await self._api_client.call_and_refresh_sensors(
                f"/set_{key}",
                sensor_entities=[wallbox_sensor_entity_id(self._hass, WALLBOX_MODE_UNIQUE_ID)]
            )
        except HomeAssistantError:
            self._pending_change = None
            self.async_write_ha_state()
            raise
        if not success:
            self._pending_change = None
            self.async_write_ha_state()
