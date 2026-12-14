#
# Home Assistant Custom Component: Enpal Webparser
#
# File: coordinator.py
#
# Description:
#   Data client and update coordinator of an entry: picks the client of the
#   configured data source, polls it (with the bounded fallback of
#   last_known_data.py), applies pushed values and keeps the repairs issue
#   of the HTML mode up to date.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

from datetime import timedelta
import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    EnpalApiClient,
    EnpalHtmlClient,
    EnpalInfluxClient,
    EnpalLocalApiClient,
    EnpalWebSocketClient,
)
from .const import (
    DATA_SOURCE_ENPAL_API,
    DEFAULT_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    ENPAL_API_AUTH_FAILURE_THRESHOLD,
    HTML_MODE_BROKEN_FIRMWARE,
)
from .last_known_data import MAX_STALE_INTERVALS, LastKnownData, mark_stale
from .runtime import EnpalConfigEntry
from .utils import box_base_url, firmware_supports_websocket

_LOGGER = logging.getLogger(__name__)


def _html_mode_issue_id(entry: EnpalConfigEntry) -> str:
    return f"html_mode_unsupported_firmware_{entry.entry_id}"


# Groups the deviceMessages page pre-renders even when the device tables
# only arrive through the WebSocket (firmware 8.51/8.52).
_PRE_RENDERED_GROUPS = {"Site Data"}


def html_mode_lacks_device_data(firmware_version, sensors) -> bool:
    """Whether HTML mode is stuck without device tables.

    Firmware 8.51 started to pre-render only "Site Data" on /deviceMessages;
    8.53 serves the device tables over HTTP again. Decide by the content,
    and only on firmware that can show the problem at all.
    """
    if not firmware_supports_websocket(firmware_version, HTML_MODE_BROKEN_FIRMWARE):
        return False
    return not any(s.get("group") not in _PRE_RENDERED_GROUPS for s in (sensors or []))


def _manage_html_mode_issue(hass, entry, firmware_version, sensors=None) -> None:
    """Surface a repairs issue when HTML mode gets no device data.

    On firmware 8.51/8.52 the /deviceMessages page only pre-renders "Site
    Data"; all device tables arrive via WebSocket, so a fixed HTML data
    source leaves almost every entity unavailable. The repair flow switches
    the entry to WebSocket mode with one click.
    """
    issue_id = _html_mode_issue_id(entry)
    if html_mode_lacks_device_data(firmware_version, sensors):
        _LOGGER.warning(
            "[Enpal] HTML mode configured but firmware %s no longer serves "
            "device data over HTTP; raising repair issue",
            firmware_version,
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="html_mode_unsupported_firmware",
            translation_placeholders={"firmware_version": firmware_version},
            data={"entry_id": entry.entry_id, "firmware_version": firmware_version},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


def create_data_client(hass: HomeAssistant, entry: EnpalConfigEntry) -> EnpalApiClient:
    """Client of the entry's data source.

    The Enpal API client is created and connected in __init__.py (it decides
    about reauth and is shared with the wallbox); the other clients are
    created here.
    """
    data_source = entry.options.get("data_source", "html")
    base_url = box_base_url(entry.options.get("url", DEFAULT_URL))
    api_client = entry.runtime_data.api_client
    if data_source == DATA_SOURCE_ENPAL_API and api_client is not None:
        _LOGGER.info("[Enpal] Using Enpal API client (push mode, beta)")
        return api_client
    if data_source == "websocket":
        _LOGGER.info("[Enpal] Using WebSocket client (push mode)")
        return EnpalWebSocketClient(base_url)
    if data_source == "influxdb":
        _LOGGER.info("[Enpal] Using InfluxDB client (expert mode)")
        return EnpalInfluxClient(
            base_url,
            token=entry.options.get("influx_token", ""),
            org=entry.options.get("influx_org", ""),
            bucket=entry.options.get("influx_bucket", "solar"),
            session=async_get_clientsession(hass),
        )
    _LOGGER.info("[Enpal] Using HTML client")
    return EnpalHtmlClient(base_url, session=async_get_clientsession(hass))


async def async_prepare_coordinator(hass: HomeAssistant, entry: EnpalConfigEntry):
    """Create the data client and the coordinator and run the first refresh."""
    _LOGGER.info("[Enpal] Preparing sensor coordinator")

    url = entry.options.get("url", DEFAULT_URL)
    interval = entry.options.get("interval", DEFAULT_INTERVAL)
    data_source = entry.options.get("data_source", "html")  # Default to HTML for backward compatibility

    _LOGGER.info("[Enpal] Configuration - URL: %s, Interval: %s, Data Source: %s",
                 url, interval, data_source)

    runtime = entry.runtime_data
    api_client = create_data_client(hass, entry)
    runtime.api_client = api_client
    if not isinstance(api_client, EnpalHtmlClient):
        # The entry may just have been switched away from HTML mode (repair flow).
        ir.async_delete_issue(hass, DOMAIN, _html_mode_issue_id(entry))

    # Short outages keep the last known values; after a few intervals without
    # new data the update fails and the entities become unavailable.
    last_known = LastKnownData("Enpal Box", interval * MAX_STALE_INTERVALS)

    async def async_update_data():
        try:
            # Enpal API: a PSK that keeps failing must not end in silently
            # unavailable entities; let Home Assistant ask for a new one.
            if (
                isinstance(api_client, EnpalLocalApiClient)
                and api_client.auth_failures >= ENPAL_API_AUTH_FAILURE_THRESHOLD
            ):
                _LOGGER.error(
                    "[Enpal API] The box rejected the PSK %d times in a row; it is "
                    "no longer valid. Asking for a new one.",
                    api_client.auth_failures,
                )
                await api_client.close()
                raise ConfigEntryAuthFailed("Enpal API PSK rejected")

            # Connect if not already connected
            if not api_client.is_connected():
                connected = await api_client.connect()
                if not connected:
                    raise UpdateFailed(f"Failed to connect to Enpal Box using {data_source}")

            # Fetch data using unified interface
            result = await api_client.fetch_data()
            sensors = result['sensors']
            if not sensors:
                # A page or query without any value (web server of the box
                # still starting, empty database window) is no new data
                # either; storing it would freeze every entity.
                raise UpdateFailed(f"No sensor values received from {result['source']}")

            _LOGGER.debug("[Enpal] Fetched %d sensors from %s", len(sensors), result['source'])

            if isinstance(api_client, EnpalHtmlClient):
                _manage_html_mode_issue(hass, entry, api_client.firmware_version, sensors)

            return last_known.store(sensors)

        except ConfigEntryAuthFailed:
            raise
        except Exception as err:
            # Flagged copies: the values are shown, but they are no new
            # reading (the DC energy counter must not integrate them).
            return mark_stale(last_known.fallback(err))

    # Both modes use the configured interval for polling.
    # WebSocket additionally processes any server-pushed data between polls.
    coordinator = DataUpdateCoordinator(
        hass,
        logger=_LOGGER,
        config_entry=entry,
        name="Enpal Box",
        update_method=async_update_data,
        update_interval=timedelta(seconds=interval),
    )

    # Register push callback for WebSocket client
    if isinstance(api_client, (EnpalWebSocketClient, EnpalLocalApiClient)):
        async def _on_push_data(result: dict) -> None:
            """Apply WebSocket push data without resetting the poll timer.

            Used by the WebSocket client and the Enpal API client.
            ``coordinator.async_set_updated_data`` reschedules the coordinator's
            interval refresh on every call.  WebSocket pushes arrive every few
            seconds, so using it here would perpetually reset the timer and the
            periodic full HTML scrape (``async_update_data`` → ``fetch_data``)
            would never fire.  That full scrape is the safety net that refreshes
            the baseline and corrects any value the incremental RenderBatch fast
            path misses (timestamp-only rows, ambiguous or temporarily
            disappearing keys).  Without it a sensor freezes at its startup
            value while only ``enpal_last_update`` keeps advancing.

            We therefore update the data and notify listeners directly and leave
            the scheduled full scrape intact.
            """
            sensors = result.get('sensors', [])
            if sensors:
                last_known.store(sensors)
                coordinator.data = sensors
                coordinator.last_update_success = True
                coordinator.async_update_listeners()
                _LOGGER.debug(
                    "[Enpal] Push update: %d sensors received", len(sensors)
                )

        api_client.set_data_callback(_on_push_data)

    runtime.coordinator = coordinator

    await coordinator.async_config_entry_first_refresh()
    return coordinator
