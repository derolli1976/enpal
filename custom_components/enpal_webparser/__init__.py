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
from .sensor import async_prepare_coordinator
from .utils import excluded_groups_from_options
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
        excluded_groups=excluded_groups_from_options(entry.options),
        on_keys=make_key_tracker(hass, entry.entry_id),
    )
    connected = await client.connect()
    if not connected:
        connected = await client.wait_until_settled(
            max_auth_failures=2, timeout=15
        )
    if not connected:
        error = client.last_error
        await client.close()
        if isinstance(error, AUTH_ERRORS):
            raise ConfigEntryAuthFailed(
                "The Enpal Box rejects the PSK or has none set up"
            )
        raise ConfigEntryNotReady(f"Enpal API not reachable: {error}")
    return client


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    _LOGGER.info("[Enpal] async_setup called during Home Assistant startup")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    _LOGGER.info("[Enpal] async_setup_entry started for entry_id: %s", entry.entry_id)
    hass.data.setdefault(DOMAIN, {})

    # Migration: Update existing config options
    new_options = dict(entry.options)
    needs_update = False
    if "data_source" not in new_options:
        _LOGGER.info("[Enpal] Migrating existing config - setting data_source to 'html'")
        new_options["data_source"] = "html"
        needs_update = True
    # Rename use_wallbox_addon -> use_wallbox
    if "use_wallbox_addon" in new_options:
        new_options["use_wallbox"] = new_options.pop("use_wallbox_addon")
        needs_update = True
    if needs_update:
        hass.config_entries.async_update_entry(entry, options=new_options)

    main_device_id = async_setup_devices(hass, entry)

    use_wallbox = entry.options.get("use_wallbox", False)
    
    platforms = ["sensor"]
    if use_wallbox:
        platforms.extend(["button", "switch", "select"])

    entry_data = {
        "config": entry.data,
        "platforms": platforms,
        "main_device_id": main_device_id,
    }

    data_source = entry.options.get("data_source", "html")
    api_client = None
    if data_source == DATA_SOURCE_ENPAL_API:
        api_client = await _async_start_enpal_api(hass, entry)
        entry_data["api_client"] = api_client

    # Create shared wallbox client for all wallbox platforms
    if use_wallbox:
        enpal_base_url = _get_enpal_base_url(entry.options)

        if api_client is not None:
            # Enpal API: control runs over the same encrypted session.
            wallbox_client = EnpalApiWallboxClient(hass, api_client)
            _LOGGER.info("[Enpal] Wallbox controlled through the Enpal API")
        elif data_source in ("websocket", "influxdb"):
            # Native Blazor mode: connect directly to Enpal Box /wallbox page.
            # InfluxDB mode also controls the wallbox natively - the database
            # only provides sensor values, not control.
            wallbox_client = WallboxApiClient(
                hass,
                enpal_base_url=enpal_base_url,
                use_native=True,
            )
            _LOGGER.info("[Enpal] Created native wallbox client for %s", enpal_base_url)
        else:
            # Legacy mode: status is read via the addon (localhost:36725), but
            # control actions (start/stop/mode) are still routed through the
            # native Blazor client when the Enpal box URL is known, falling
            # back to the addon if Blazor is unavailable.
            wallbox_client = WallboxApiClient(
                hass,
                enpal_base_url=enpal_base_url,
                use_native=False,
            )
            _LOGGER.info(
                "[Enpal] Created legacy addon wallbox client (Blazor control fallback: %s)",
                enpal_base_url,
            )

        entry_data["wallbox_client"] = wallbox_client

    hass.data[DOMAIN][entry.entry_id] = entry_data

    _LOGGER.debug("[Enpal] Entry options: %s", entry.options)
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


async def _async_close_entry_clients(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Stop this entry's polling and sockets, including partially started entries."""
    domain_data = hass.data.get(DOMAIN, {})
    runtime = domain_data.get(entry.entry_id, {})
    for key in ("coordinator", "wallbox_coordinator"):
        coordinator = runtime.get(key)
        if coordinator is not None:
            try:
                await coordinator.async_shutdown()
            except Exception as err:
                _LOGGER.warning("[Enpal] Error stopping %s: %s", key, err)
    for key in ("api_client", "wallbox_client"):
        client = runtime.get(key)
        if client is not None:
            try:
                if key == "api_client":
                    client.set_data_callback(None)
                await client.close()
            except Exception as err:
                _LOGGER.warning("[Enpal] Error closing %s: %s", key, err)
    if domain_data.get("coordinator") is runtime.get("coordinator"):
        domain_data.pop("coordinator", None)
    domain_data.pop(entry.entry_id, None)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    _LOGGER.info("[Enpal] async_unload_entry called for entry_id: %s", entry.entry_id)
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, runtime.get("platforms", [])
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
