# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: __init__.py
#
# Description:
#   Home Assistant integration setup for Enpal Webparser.
#   Handles initial integration setup, config entry setup, and platform loading/unloading.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# See README.md for setup and usage instructions.
#

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_PSK,
    DATA_SOURCE_ENPAL_API,
    DOMAIN,
)
from .devices import async_setup_devices
from .enpal_api_offer import async_start_enpal_api_check
from .runtime import EnpalConfigEntry, EnpalRuntimeData, entry_runtime
from .utils import box_base_url
from .coordinator import async_prepare_coordinator
from .wallbox_api import EnpalApiWallboxClient, WallboxApiClient

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_LOGGER = logging.getLogger(__name__)


async def _async_start_enpal_api(hass: HomeAssistant, entry: ConfigEntry):
    """Create the Enpal API client and wait for its first snapshot.

    Raises ConfigEntryAuthFailed (Home Assistant then asks for a new PSK)
    when the box keeps rejecting the PSK or has none set up, and
    ConfigEntryNotReady when the box is merely not reachable.
    """
    from .api.enpal_api_client import AUTH_ERRORS, EnpalLocalApiClient, parse_psk
    from .enpal_api_keys import make_key_tracker

    try:
        psk = parse_psk(entry.data.get(CONF_PSK, ""))
    except ValueError:
        raise ConfigEntryAuthFailed("No valid PSK for the Enpal API configured") from None

    client = EnpalLocalApiClient(
        async_get_clientsession(hass),
        box_base_url(entry.options.get("url", "")),
        psk,
        on_keys=make_key_tracker(hass, entry.entry_id),
    )
    try:
        connected = await client.connect()
        if not connected:
            connected = await client.wait_until_settled(
                max_auth_failures=2, timeout=15
            )
    except BaseException:
        # Setup cancelled (entry unloaded or reloaded meanwhile) or failed:
        # stop the runner, it would keep reconnecting and hold one of the
        # few sessions the box allows.
        await client.close()
        raise
    if not connected:
        error = client.last_error
        await client.close()
        if isinstance(error, AUTH_ERRORS):
            raise ConfigEntryAuthFailed(
                "The Enpal Box rejects the PSK or has none set up"
            )
        raise ConfigEntryNotReady(f"Enpal API not reachable: {error}")
    return client


# Options without effect: group selection and HTTP timeout (1.2), the
# wallbox switch (1.3, the wallbox is set up when the box reports one).
_STALE_OPTIONS = ("groups", "excluded_groups", "timeout", "use_wallbox", "use_wallbox_addon")


def migrate_options(options: dict) -> dict:
    """Options of an older config entry in the form of version 1.3."""
    new_options = {key: value for key, value in options.items() if key not in _STALE_OPTIONS}
    # Entries from before the data source choice read the HTML page.
    new_options.setdefault("data_source", "html")
    return new_options


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring a config entry to version 1.3 (removes the stale options)."""
    if entry.version > 1:
        # Written by a newer version of the integration.
        return False
    if entry.minor_version < 3:
        hass.config_entries.async_update_entry(
            entry, options=migrate_options(dict(entry.options)), minor_version=3
        )
        _LOGGER.info("[Enpal] Config entry %s migrated to version 1.3", entry.entry_id)
    return True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    _LOGGER.info("[Enpal] async_setup called during Home Assistant startup")
    return True


async def _async_wallbox_page_available(hass: HomeAssistant, entry: ConfigEntry,
                                        data_source: str) -> bool:
    """Whether the box has the /wallbox page (firmware 8.50 or newer).

    WebSocket mode needs that firmware anyway. HTML and InfluxDB mode ask
    the box for its firmware; an unknown version counts as new enough.
    """
    if data_source == "websocket":
        return True
    from .config_flow import get_firmware_version, wallbox_firmware_ok

    return wallbox_firmware_ok(await get_firmware_version(hass, entry.options.get("url", "")))


async def async_setup_entry(hass: HomeAssistant, entry: EnpalConfigEntry) -> bool:
    _LOGGER.info("[Enpal] async_setup_entry started for entry_id: %s", entry.entry_id)

    main_device_id = async_setup_devices(hass, entry)

    # The wallbox platforms are always set up; they stay empty until the box
    # delivers wallbox values (wallbox_api.async_on_wallbox).
    platforms = [Platform.SENSOR, Platform.BUTTON, Platform.SWITCH, Platform.SELECT]

    runtime = EnpalRuntimeData(platforms=platforms, main_device_id=main_device_id)
    entry.runtime_data = runtime

    data_source = entry.options.get("data_source", "html")
    api_client = None
    if data_source == DATA_SOURCE_ENPAL_API:
        api_client = await _async_start_enpal_api(hass, entry)
        runtime.api_client = api_client

    # Shared wallbox client of the wallbox platforms.
    enpal_base_url = box_base_url(entry.options.get("url", ""))
    if api_client is not None:
        # Enpal API: control runs over the same encrypted session.
        runtime.wallbox_client = EnpalApiWallboxClient(hass, api_client)
    elif await _async_wallbox_page_available(hass, entry, data_source):
        # WebSocket, HTML and InfluxDB: the buttons of the Blazor /wallbox
        # page of the box (firmware 8.50+); the database of the InfluxDB
        # mode only provides sensor values.
        runtime.wallbox_client = WallboxApiClient(hass, enpal_base_url=enpal_base_url)
    else:
        _LOGGER.info("[Enpal] Firmware before 8.50: no wallbox control")

    _LOGGER.info("[Enpal] Setting up platforms for entry: %s", platforms)

    # Validate the first fetch before HA registers any platform.
    try:
        await async_prepare_coordinator(hass, entry)
    except (Exception, asyncio.CancelledError):
        await _async_close_entry_clients(hass, entry)
        raise

    try:
        await hass.config_entries.async_forward_entry_setups(entry, platforms)
    except (Exception, asyncio.CancelledError):
        # A failed/cancelled forward can leave successful platforms registered.
        try:
            await hass.config_entries.async_unload_platforms(entry, platforms)
        finally:
            await _async_close_entry_clients(hass, entry)
        raise

    # No update listener: changed options reload the entry through
    # OptionsFlowWithReload (config_flow.py), and the other flows that change
    # the entry (reauth, repairs, PSK renewal) schedule the reload themselves.

    # Suggest the Enpal API once the box firmware offers it.
    async_start_enpal_api_check(hass, entry)

    _LOGGER.info("[Enpal] async_setup_entry completed successfully for entry_id: %s", entry.entry_id)
    return True


async def _async_close_entry_clients(hass: HomeAssistant, entry: EnpalConfigEntry) -> None:
    """Stop this entry's polling and sockets, including partially started entries."""
    runtime = entry_runtime(entry)
    if runtime is None:
        return
    for key in ("coordinator", "wallbox_coordinator"):
        coordinator = getattr(runtime, key)
        if coordinator is not None:
            try:
                await coordinator.async_shutdown()
            except Exception as err:
                _LOGGER.warning("[Enpal] Error stopping %s: %s", key, err)
    for key in ("api_client", "wallbox_client"):
        client = getattr(runtime, key)
        if client is not None:
            try:
                if key == "api_client":
                    client.set_data_callback(None)
                await client.close()
            except Exception as err:
                _LOGGER.warning("[Enpal] Error closing %s: %s", key, err)
    # A retried setup builds new clients; drop the closed ones.
    runtime.coordinator = runtime.wallbox_coordinator = None
    runtime.api_client = runtime.wallbox_client = None


async def async_unload_entry(hass: HomeAssistant, entry: EnpalConfigEntry) -> bool:
    _LOGGER.info("[Enpal] async_unload_entry called for entry_id: %s", entry.entry_id)
    runtime = entry_runtime(entry)
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, runtime.platforms if runtime else []
    )
    if unloaded:
        await _async_close_entry_clients(hass, entry)
        _LOGGER.info("[Enpal] Entry %s unloaded and clients closed", entry.entry_id)
    else:
        _LOGGER.warning("[Enpal] Failed to unload entry %s", entry.entry_id)
    return unloaded


# Prefixes of the repair issues raised per config entry ("<prefix>_<entry_id>").
ENTRY_ISSUE_PREFIXES = (
    "enpal_api_available",
    "legacy_wallbox_addon",
    "wallbox_status_source_missing",
    "html_mode_unsupported_firmware",
)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the stored Enpal API key list and the repair issues of a removed entry.

    Without this the issues stayed until the next restart and their repair
    flow ended with "entry not found".
    """
    from homeassistant.helpers import issue_registry as ir

    from .enpal_api_keys import async_remove_key_store

    await async_remove_key_store(hass, entry.entry_id)
    for prefix in ENTRY_ISSUE_PREFIXES:
        ir.async_delete_issue(hass, DOMAIN, f"{prefix}_{entry.entry_id}")
