#
# Home Assistant Custom Component: Enpal Webparser
#
# File: enpal_api_offer.py
#
# Description:
#   Repairs hints around the Enpal API, checked at setup and then every few
#   hours:
#     - Entries on another data source (HTML, WebSocket, InfluxDB) ask the
#       PSK status endpoint of the box. If the box answers, a fixable issue
#       appears; its flow (repairs.py) sets up the PSK and switches the data
#       source.
#     - Every entry gets an issue while the legacy wallbox add-on still
#       answers: the integration controls the wallbox itself and no longer
#       uses the add-on.
#
#   The status endpoint is plain HTTP and needs no PSK; it does not count
#   against the session limit of the box.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

import asyncio
import logging
from datetime import timedelta

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .api.enpal_api_client import (
    ApiNotSupported,
    EnpalApiError,
    ProtocolError,
    host_from_url,
    psk_status,
)
from .const import DATA_SOURCE_ENPAL_API, DEFAULT_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)

ISSUE_PREFIX = "enpal_api_available"
LEGACY_ADDON_ISSUE_PREFIX = "legacy_wallbox_addon"
CHECK_INTERVAL = timedelta(hours=6)
CHECK_TIMEOUT = 10
ADDON_TIMEOUT = 5
# HTTP API of the legacy wallbox add-on; only asked whether it still runs.
LEGACY_ADDON_ENDPOINT = "http://localhost:36725/wallbox"


def enpal_api_issue_id(entry_id: str) -> str:
    return f"{ISSUE_PREFIX}_{entry_id}"


def legacy_addon_issue_id(entry_id: str) -> str:
    return f"{LEGACY_ADDON_ISSUE_PREFIX}_{entry_id}"


def offers_switch(entry: ConfigEntry) -> bool:
    """Whether the entry runs on a data source other than the Enpal API."""
    return entry.options.get("data_source", "html") != DATA_SOURCE_ENPAL_API


async def async_check_enpal_api(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask the box whether it offers the Enpal API and raise/clear the issue.

    A box that answers raises the issue, a box without the endpoint (or with
    an answer we do not understand) clears it. When the box is not reachable
    the issue stays as it is; a short outage must not hide it.
    """
    issue_id = enpal_api_issue_id(entry.entry_id)
    if not offers_switch(entry):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return

    host = host_from_url(entry.options.get("url", DEFAULT_URL))
    try:
        status = await psk_status(async_get_clientsession(hass), host, timeout=CHECK_TIMEOUT)
    except (ApiNotSupported, ProtocolError):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    except EnpalApiError as err:
        _LOGGER.debug("[Enpal] Enpal API check skipped, box not reachable: %s", err)
        return
    except Exception as err:  # noqa: BLE001 - never break the entry for a hint
        _LOGGER.debug("[Enpal] Enpal API check failed: %s", err)
        return

    firmware = status.box_version or "?"
    _LOGGER.info(
        "[Enpal] The box (firmware %s) offers the Enpal API; suggesting the switch",
        firmware,
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_PREFIX,
        translation_placeholders={"firmware_version": firmware},
        data={"entry_id": entry.entry_id, "firmware_version": firmware},
    )


async def legacy_wallbox_addon_running(hass: HomeAssistant) -> bool:
    """Whether the legacy wallbox add-on answers on its local port."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            f"{LEGACY_ADDON_ENDPOINT}/status",
            timeout=aiohttp.ClientTimeout(total=ADDON_TIMEOUT),
        ) as resp:
            return resp.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return False


async def async_check_legacy_wallbox_addon(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Ask to uninstall the legacy wallbox add-on.

    The integration controls the wallbox itself (Enpal API or the /wallbox
    page of the box) and no longer uses the add-on with any data source; if
    it still runs it could send wallbox commands of its own.
    """
    issue_id = legacy_addon_issue_id(entry.entry_id)
    if not await legacy_wallbox_addon_running(hass):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    _LOGGER.warning(
        "[Enpal] The legacy wallbox add-on still runs; the integration no longer "
        "uses it and it should be uninstalled"
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=LEGACY_ADDON_ISSUE_PREFIX,
    )


async def async_check_data_source_hints(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Enpal API offer for other sources, add-on hint for every entry."""
    await async_check_enpal_api(hass, entry)
    await async_check_legacy_wallbox_addon(hass, entry)


@callback
def async_start_enpal_api_check(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Check now (in the background) and then every CHECK_INTERVAL."""
    entry.async_create_background_task(
        hass, async_check_data_source_hints(hass, entry), f"{DOMAIN}_data_source_hints"
    )

    async def _periodic(_now) -> None:
        await async_check_data_source_hints(hass, entry)

    entry.async_on_unload(async_track_time_interval(hass, _periodic, CHECK_INTERVAL))
