# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: repairs.py
#
# Description:
#   Repair flows for the Enpal Webparser integration:
#     - wallbox control is enabled but no matching "Wallbox Status" source
#       sensor could be auto-detected (e.g. firmware naming variants); the
#       flow stores the picked sensor in the ``wallbox_status_source`` option
#     - HTML mode on firmware without device data: switch to WebSocket mode
#     - the box firmware offers the Enpal API: set up the PSK and switch
#       the data source (see enpal_api_offer.py)
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

import logging
from typing import Any

import voluptuous as vol

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .api.enpal_api_client import EnpalApiError, host_from_url, parse_psk
from .config_flow import get_wallbox_source_options, wallbox_source_selector
from .const import CONF_PSK, DATA_SOURCE_ENPAL_API, DEFAULT_URL
from .enpal_api_flow import EnpalApiPskFlowMixin, async_test_psk, entry_data_with_psk
from .enpal_api_offer import ISSUE_PREFIX as ENPAL_API_ISSUE_PREFIX

# Unique ids that the Enpal API gives a new id: the battery lifetime counters
# sit on the Inverter card of firmware 8.50 to 8.52, the API puts them on the
# battery (energy_battery_*_lifetime) like the 8.53 page.
IDS_CHANGED_BY_ENPAL_API = (
    "inverter_energy_battery_charge_lifetime",
    "inverter_energy_battery_discharge_lifetime",
)

_LOGGER = logging.getLogger(__name__)


class WallboxStatusSourceRepairFlow(RepairsFlow):
    """Let the user select the raw Wallbox status sensor."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_select()

    async def async_step_select(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        if user_input is not None:
            options = dict(entry.options)
            options["wallbox_status_source"] = user_input["wallbox_status_source"]
            self.hass.config_entries.async_update_entry(entry, options=options)
            # After the reload sensor.py re-evaluates the source and deletes
            # the issue if it now resolves.
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            _LOGGER.info(
                "[Enpal] Wallbox status source set to %s via repair flow",
                user_input["wallbox_status_source"],
            )
            return self.async_create_entry(title="", data={})

        url = entry.options.get("url", DEFAULT_URL)
        sources = await get_wallbox_source_options(self.hass, url, self._entry_id)

        schema = vol.Schema(
            {
                vol.Required(
                    "wallbox_status_source",
                    default=entry.options.get("wallbox_status_source", "auto"),
                ): wallbox_source_selector(sources)
            }
        )
        return self.async_show_form(step_id="select", data_schema=schema)


class HtmlModeUnsupportedRepairFlow(RepairsFlow):
    """Switch the data source from HTML to WebSocket with one confirmation.

    Raised when the entry is fixed to HTML mode but the box runs firmware
    8.51+, where the /deviceMessages page no longer contains the device data.
    """

    def __init__(self, entry_id: str, firmware_version: str) -> None:
        self._entry_id = entry_id
        self._firmware_version = firmware_version

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        if user_input is not None:
            options = dict(entry.options)
            options["data_source"] = "websocket"
            self.hass.config_entries.async_update_entry(entry, options=options)
            # The issue is deleted when the entry sets up in WebSocket mode.
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            _LOGGER.info(
                "[Enpal] Data source switched to websocket via repair flow "
                "(firmware %s)",
                self._firmware_version,
            )
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"firmware_version": self._firmware_version},
        )


class EnpalApiAvailableRepairFlow(EnpalApiPskFlowMixin, RepairsFlow):
    """Switch to the Enpal API once the box firmware offers it.

    Explains the switch, sets up the PSK with the shared steps (new key from
    the box or an existing one) and then stores key and data source in one
    entry update, so the entry reloads once, directly in Enpal API mode.
    """

    def __init__(self, entry_id: str, firmware_version: str) -> None:
        self._entry_id = entry_id
        self._firmware_version = firmware_version

    def _entry(self):
        return self.hass.config_entries.async_get_entry(self._entry_id)

    def _entities_getting_new_ids(self, entry) -> list[str]:
        """Entity ids in use now that the Enpal API replaces by new ones."""
        registry = er.async_get(self.hass)
        changed = []
        for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
            if reg_entry.unique_id not in IDS_CHANGED_BY_ENPAL_API:
                continue
            state = self.hass.states.get(reg_entry.entity_id)
            # Left over from an earlier data source: not in use, no hint.
            if state is None or state.state == STATE_UNAVAILABLE:
                continue
            changed.append(reg_entry.entity_id)
        return sorted(changed)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm_new_ids(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm(user_input)

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = self._entry()
        if entry is None:
            return self.async_abort(reason="entry_not_found")

        if user_input is not None:
            self._api_host = host_from_url(entry.options.get("url", DEFAULT_URL))
            stored = entry.data.get(CONF_PSK)
            if stored:
                # A key from an earlier Enpal API setup may still be valid.
                try:
                    await async_test_psk(self.hass, self._api_host, parse_psk(stored))
                except (ValueError, EnpalApiError) as err:
                    _LOGGER.info("[Enpal API] Stored PSK not usable (%s), setting up a key",
                                 type(err).__name__)
                else:
                    return await self._async_api_psk_done(stored, new_key=False)
            return await self.async_step_api_psk()

        changed = self._entities_getting_new_ids(entry)
        if changed:
            return self.async_show_form(
                step_id="confirm_new_ids",
                data_schema=vol.Schema({}),
                description_placeholders={
                    "firmware_version": self._firmware_version,
                    "entities": "\n".join(f"- `{entity_id}`" for entity_id in changed),
                },
            )
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"firmware_version": self._firmware_version},
        )

    async def _async_api_psk_done(self, psk_hex: str, new_key: bool):
        entry = self._entry()
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        options = {**entry.options, "data_source": DATA_SOURCE_ENPAL_API}
        # One update and one reload, directly in Enpal API mode. A new key is
        # stored before it is shown, so closing the dialog cannot lose it.
        self.hass.config_entries.async_update_entry(
            entry, data=entry_data_with_psk(dict(entry.data), psk_hex), options=options
        )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        _LOGGER.info(
            "[Enpal] Data source switched to the Enpal API via repair flow (firmware %s)",
            self._firmware_version,
        )
        if new_key:
            self._api_shown_psk = psk_hex
            return await self.async_step_api_psk_show()
        return self.async_create_entry(title="", data={})

    async def _async_api_psk_shown(self):
        return self.async_create_entry(title="", data={})


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, Any] | None,
) -> RepairsFlow:
    """Create the repair flow for an Enpal issue."""
    entry_id = (data or {}).get("entry_id", "")
    if issue_id.startswith(ENPAL_API_ISSUE_PREFIX):
        firmware_version = (data or {}).get("firmware_version", "?")
        return EnpalApiAvailableRepairFlow(entry_id, firmware_version)
    if issue_id.startswith("html_mode_unsupported_firmware"):
        firmware_version = (data or {}).get("firmware_version", "?")
        return HtmlModeUnsupportedRepairFlow(entry_id, firmware_version)
    return WallboxStatusSourceRepairFlow(entry_id)
