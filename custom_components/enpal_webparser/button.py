# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: button.py
#
# Description:
#   Home Assistant button platform for Enpal wallbox actions.
#   Provides start/stop charging and mode selection buttons for Enpal wallbox integration.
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

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.entity import EntityCategory

from .devices import GROUP_WALLBOX, EnpalDeviceEntity
from .wallbox_api import (
    WALLBOX_MODE_UNIQUE_ID,
    WALLBOX_STATUS_UNIQUE_ID,
    WallboxApiClient,
    wallbox_sensor_entity_id,
)


_LOGGER = logging.getLogger(__name__)

MODES = ("eco", "full", "solar", "smart")


async def async_setup_entry(hass, config_entry, async_add_entities):
    if not config_entry.options.get("use_wallbox", False):
        _LOGGER.debug("[Enpal] Wallbox control is disabled, skipping button setup.")
        return

    _LOGGER.info("[Enpal] Setting up Wallbox buttons")

    # Use shared wallbox client from entry data
    api_client = config_entry.runtime_data.wallbox_client
    if api_client is None:
        _LOGGER.error("[Enpal] No wallbox client available, skipping button setup")
        return

    # The last argument is the entity id from before 4.0.0, when the buttons
    # had German names ("Wallbox Ladevorgang starten").
    buttons = [
        EnpalWallboxButton(hass, api_client, "start", "start_charging",
                           "button.wallbox_ladevorgang_starten"),
        EnpalWallboxButton(hass, api_client, "stop", "stop_charging",
                           "button.wallbox_ladevorgang_stoppen"),
    ]
    for mode in MODES:
        buttons.append(EnpalWallboxButton(
            hass, api_client, f"set_{mode}", f"set_mode_{mode}",
            f"button.wallbox_modus_{mode}_aktivieren",
        ))

    async_add_entities(buttons)
    _LOGGER.info("[Enpal] Wallbox buttons successfully added")


class EnpalWallboxButton(EnpalDeviceEntity, ButtonEntity):
    _enpal_group = GROUP_WALLBOX

    def __init__(self, hass, api_client: WallboxApiClient, action: str,
                 translation_key: str, entity_id: str):
        """Initialize the wallbox button.

        Args:
            hass: Home Assistant instance
            api_client: Wallbox API client instance
            action: Action to perform (start, stop, set_eco, set_full, set_solar, set_smart)
            translation_key: Key of the button name in the translations
            entity_id: Suggested entity id (the one from before 4.0.0)
        """
        self._hass = hass
        self._api_client = api_client
        self._action = action
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"enpal_wallbox_button_{action}"
        self.entity_id = entity_id
        self._attr_entity_category = EntityCategory.CONFIG

    async def async_press(self):
        """Handle button press."""
        _LOGGER.info("[Enpal] Button pressed: %s", self.entity_id)
        
        # Map action to API client method
        action_map = {
            "start": self._api_client.start_charging,
            "stop": self._api_client.stop_charging,
            "set_eco": self._api_client.set_mode_eco,
            "set_solar": self._api_client.set_mode_solar,
            "set_full": self._api_client.set_mode_full,
            "set_smart": self._api_client.set_mode_smart,
        }
        
        api_method = action_map.get(self._action)
        if not api_method:
            _LOGGER.error("[Enpal] Unknown action: %s", self._action)
            return
        
        # Call API and refresh sensors
        endpoint = f"/{self._action}"
        await self._api_client.call_and_refresh_sensors(
            endpoint,
            sensor_entities=[
                wallbox_sensor_entity_id(self._hass, WALLBOX_MODE_UNIQUE_ID),
                wallbox_sensor_entity_id(self._hass, WALLBOX_STATUS_UNIQUE_ID),
            ]
        )
