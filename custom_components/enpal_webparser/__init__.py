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
# Compatible with Home Assistant Core 2024.x and later.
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
from .sensor import async_prepare_coordinator
from .wallbox_api import EnpalApiWallboxClient, WallboxApiClient

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_LOGGER = logging.getLogger(__name__)


def _get_enpal_base_url(options: dict) -> str:
    """Derive the Enpal Box base URL from the configured deviceMessages URL."""
    url = options.get("url", "")
    return url.replace("/deviceMessages", "").rstrip("/")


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
        _get_enpal_base_url(entry.options),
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


# Options without effect since 3.4.0b6/b8 (group selection, HTTP timeout);
# version 1.2 of the config entry no longer has them.
_STALE_OPTIONS = ("groups", "excluded_groups", "timeout")


def migrate_options(options: dict) -> dict:
    """Options of a version 1.1 config entry in the form of version 1.2."""
    new_options = {key: value for key, value in options.items() if key not in _STALE_OPTIONS}
    # Entries from before the data source choice read the HTML page.
    new_options.setdefault("data_source", "html")
    if "use_wallbox_addon" in new_options:
        new_options["use_wallbox"] = new_options.pop("use_wallbox_addon")
    return new_options


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring a config entry to version 1.2 (removes the stale options)."""
    if entry.version > 1:
        # Written by a newer version of the integration.
        return False
    if entry.minor_version < 2:
        hass.config_entries.async_update_entry(
            entry, options=migrate_options(dict(entry.options)), minor_version=2
        )
        _LOGGER.info("[Enpal] Config entry %s migrated to version 1.2", entry.entry_id)
    return True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    _LOGGER.info("[Enpal] async_setup called during Home Assistant startup")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EnpalConfigEntry) -> bool:
    _LOGGER.info("[Enpal] async_setup_entry started for entry_id: %s", entry.entry_id)

    main_device_id = async_setup_devices(hass, entry)

    use_wallbox = entry.options.get("use_wallbox", False)
    
    platforms = [Platform.SENSOR]
    if use_wallbox:
        platforms.extend([Platform.BUTTON, Platform.SWITCH, Platform.SELECT])

    runtime = EnpalRuntimeData(platforms=platforms, main_device_id=main_device_id)
    entry.runtime_data = runtime

    data_source = entry.options.get("data_source", "html")
    api_client = None
    if data_source == DATA_SOURCE_ENPAL_API:
        api_client = await _async_start_enpal_api(hass, entry)
        runtime.api_client = api_client

    # Create shared wallbox client for all wallbox platforms
    if use_wallbox:
        enpal_base_url = _get_enpal_base_url(entry.options)

        if api_client is not None:
            # Enpal API: control runs over the same encrypted session.
            wallbox_client = EnpalApiWallboxClient(hass, api_client)
            _LOGGER.info("[Enpal] Wallbox controlled through the Enpal API")
        else:
            # WebSocket, HTML and InfluxDB: the buttons of the Blazor /wallbox
            # page of the box (firmware 8.50+); the database of the InfluxDB
            # mode only provides sensor values.
            wallbox_client = WallboxApiClient(hass, enpal_base_url=enpal_base_url)
            _LOGGER.info("[Enpal] Wallbox controlled through the /wallbox page of %s",
                         enpal_base_url)

        runtime.wallbox_client = wallbox_client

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

    # Reload integration when options change (e.g. wallbox enabled/disabled)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Suggest the Enpal API once the box firmware offers it.
    async_start_enpal_api_check(hass, entry)

    _LOGGER.info("[Enpal] async_setup_entry completed successfully for entry_id: %s", entry.entry_id)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload integration when options change."""
    from .enpal_api_flow import consume_skip_reload

    if consume_skip_reload(hass, entry.entry_id):
        # A reauth flow stored a new PSK and reloads when it ends.
        _LOGGER.debug("[Enpal] Entry updated by a running reauth flow, reload deferred")
        return
    _LOGGER.info("[Enpal] Options changed, reloading integration")
    await hass.config_entries.async_reload(entry.entry_id)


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


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the stored Enpal API key list of a removed entry."""
    from .enpal_api_keys import async_remove_key_store

    await async_remove_key_store(hass, entry.entry_id)
