# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: wallbox_api.py
#
# Description:
#   Centralized Wallbox API client for Enpal wallbox control.
#   - WallboxApiClient: clicks the buttons of the Blazor /wallbox page of
#     the Enpal Box (firmware 8.50+); used by the WebSocket, HTML and
#     InfluxDB data sources.
#   - EnpalApiWallboxClient: control through the official Enpal API.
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
from collections.abc import Callable
import functools
import logging
from typing import Optional

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Unique ids of the wallbox mode and status sensors (sensor.py). Switch,
# select, buttons and the wallbox power sensor follow these entities. Users
# can rename them, so their entity ids are looked up in the registry.
def wallbox_signal(entry_id: str) -> str:
    """Dispatcher signal: the box of the entry delivers wallbox values."""
    return f"enpal_wallbox_ready_{entry_id}"


def wallbox_present(data) -> bool:
    """Whether the box delivers values of a wallbox.

    A wallbox shows as values of the Wallbox group (card of the web page,
    deviceType of the Enpal API) that carry a value.
    """
    for sensor in data or []:
        if sensor.get("group") != "Wallbox" or sensor.get("available") is False:
            continue
        if sensor.get("value") not in (None, ""):
            return True
    return False


@callback
def async_on_wallbox(hass: HomeAssistant, entry, add_entities: Callable[[], None]) -> None:
    """Run *add_entities* once the box delivers wallbox values.

    The wallbox platforms are always set up; without a wallbox they stay
    empty. On firmware 8.51 the wallbox rows only arrive by push after the
    setup, so the sensor platform signals when it found them.
    """
    if entry.runtime_data.wallbox_client is None:
        return  # no way to control the wallbox (firmware before 8.50)
    if entry.runtime_data.wallbox_ready:
        add_entities()
        return
    done = False

    @callback
    def _ready() -> None:
        nonlocal done
        if not done:
            done = True
            add_entities()

    entry.async_on_unload(
        async_dispatcher_connect(hass, wallbox_signal(entry.entry_id), _ready)
    )


WALLBOX_MODE_UNIQUE_ID = "wallbox_mode"
WALLBOX_STATUS_UNIQUE_ID = "wallbox_status"
_DEFAULT_ENTITY_IDS = {
    WALLBOX_MODE_UNIQUE_ID: "sensor.wallbox_lademodus",
    WALLBOX_STATUS_UNIQUE_ID: "sensor.wallbox_status",
}


def wallbox_default_entity_id(unique_id: str) -> str:
    """Entity id a wallbox sensor suggests when it is registered."""
    return _DEFAULT_ENTITY_IDS[unique_id]


def wallbox_sensor_entity_id(hass: HomeAssistant, unique_id: str) -> str:
    """Entity id of a wallbox sensor; its default before it is registered."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    return entity_id or wallbox_default_entity_id(unique_id)


class WallboxApiClient:
    """Wallbox control through the /wallbox page of the Enpal Box.

    Clicks the buttons of the Blazor page (firmware 8.50+) and reads mode and
    status from it. Failed actions raise ``HomeAssistantError`` so the UI
    shows them.
    """

    def __init__(self, hass: HomeAssistant, enpal_base_url: Optional[str] = None):
        """Initialize the Wallbox API client.

        Args:
            hass: Home Assistant instance
            enpal_base_url: Base URL of the Enpal Box (e.g. http://192.168.2.70)
        """
        self._hass = hass
        self._enpal_base_url = enpal_base_url
        self._blazor_client = None
        # One /wallbox circuit serves clicks and status polls. The lock keeps a
        # status poll from reconnecting it in the middle of a click, and two
        # clicks from overlapping. Never hold it across a sensor refresh: that
        # polls the status and needs the lock itself.
        self._lock = asyncio.Lock()
        self._closed = False

    async def _ensure_blazor_client(self) -> bool:
        """Ensure the Blazor client is connected and not stale.

        After close() (entry unloaded) no new connection is opened: a late
        status poll would otherwise leave a session nothing closes.
        """
        if self._closed or not self._enpal_base_url:
            return False

        from .api.wallbox_client import WallboxBlazorClient

        if self._blazor_client is None:
            self._blazor_client = WallboxBlazorClient(
                self._enpal_base_url, http_session=async_get_clientsession(self._hass)
            )

        return await self._blazor_client.ensure_fresh_connection()

    async def _control(self, action_name: str, blazor_action) -> bool:
        """Run a control action on the /wallbox page of the box.

        Args:
            action_name: Human-readable action name for logging.
            blazor_action: Zero-arg coroutine function performing the Blazor click.

        Returns:
            True when the click succeeded.

        Raises:
            HomeAssistantError: The page is not reachable or the click failed.
        """
        async with self._lock:
            if not await self._ensure_blazor_client():
                _LOGGER.warning(
                    "[Enpal] Wallbox %s failed: the /wallbox page of the box is not reachable",
                    action_name,
                )
                raise HomeAssistantError(
                    f"Wallbox {action_name} failed: the wallbox page of the Enpal Box "
                    "is not reachable"
                )
            try:
                succeeded = await blazor_action()
            except Exception as err:  # noqa: BLE001 - reported to the UI below
                _LOGGER.warning("[Enpal] Wallbox %s via Blazor raised %s", action_name, err)
                raise HomeAssistantError(f"Wallbox {action_name} failed: {err}") from err
        if not succeeded:
            _LOGGER.warning("[Enpal] Wallbox %s via Blazor failed", action_name)
            raise HomeAssistantError(f"Wallbox {action_name} failed")
        _LOGGER.info("[Enpal] Wallbox %s via Blazor succeeded", action_name)
        return True

    async def close(self) -> None:
        """Close the Blazor client once a running click or poll is done."""
        self._closed = True
        async with self._lock:
            if self._blazor_client:
                await self._blazor_client.close()
                self._blazor_client = None

    async def start_charging(self) -> bool:
        """Start wallbox charging."""
        _LOGGER.info("[Enpal] Starting wallbox charging")
        return await self._control("start", lambda: self._blazor_client.start_charging())

    async def stop_charging(self) -> bool:
        """Stop wallbox charging."""
        _LOGGER.info("[Enpal] Stopping wallbox charging")
        return await self._control("stop", lambda: self._blazor_client.stop_charging())

    async def set_mode_eco(self) -> bool:
        """Set wallbox to Eco mode."""
        _LOGGER.info("[Enpal] Setting wallbox to Eco mode")
        return await self._control("set Eco", lambda: self._blazor_client.set_mode("eco"))

    async def set_mode_solar(self) -> bool:
        """Set wallbox to Solar mode."""
        _LOGGER.info("[Enpal] Setting wallbox to Solar mode")
        return await self._control("set Solar", lambda: self._blazor_client.set_mode("solar"))

    async def set_mode_full(self) -> bool:
        """Set wallbox to Full mode."""
        _LOGGER.info("[Enpal] Setting wallbox to Full mode")
        return await self._control("set Full", lambda: self._blazor_client.set_mode("full"))

    async def set_mode_smart(self) -> bool:
        """Set wallbox to Smart mode."""
        _LOGGER.info("[Enpal] Setting wallbox to Smart mode")
        return await self._control("set Smart", lambda: self._blazor_client.set_mode("smart"))

    async def get_status(self) -> Optional[dict]:
        """Mode and status read from the /wallbox page.

        Returns:
            Status dict with 'mode' and 'status' keys, or None if failed
        """
        async with self._lock:
            if not await self._ensure_blazor_client():
                return None
            return await self._blazor_client.get_wallbox_data()

    async def call_and_refresh_sensors(
        self,
        endpoint: str,
        sensor_entities: list[str],
        wait_time: float = 2.0
    ) -> bool:
        """Run a wallbox action and refresh related sensors.
        
        Args:
            endpoint: Action key (e.g. "/start", "/set_eco")
            sensor_entities: List of sensor entity IDs to refresh
            wait_time: Seconds to wait before refreshing sensors
            
        Returns:
            True if API call was successful
        """
        # Map action keys to control actions (Blazor page or Enpal API).
        endpoint_map = {
            "/start": self.start_charging,
            "/stop": self.stop_charging,
            "/set_eco": self.set_mode_eco,
            "/set_solar": self.set_mode_solar,
            "/set_full": self.set_mode_full,
            "/set_smart": self.set_mode_smart,
        }
        action = endpoint_map.get(endpoint)
        if action is None:
            _LOGGER.warning("[Enpal] Unknown wallbox endpoint: %s", endpoint)
            return False
        success = await action()
        
        if success and sensor_entities:
            # Wait for wallbox to process the change
            await asyncio.sleep(wait_time)

            # Trigger sensor updates
            await self._hass.services.async_call(
                "homeassistant",
                "update_entity",
                {"entity_id": sensor_entities},
                blocking=True
            )
            _LOGGER.debug("[Enpal] Triggered refresh for sensors: %s", sensor_entities)

        return success


# Stream keys that reflect the wallbox state in Enpal API mode.
API_MODE_KEY = "Mode.Charge.Connector.1"
API_STATUS_KEY = "Status.Wallbox.Connector.1"

# UI mode -> charge mode of the Enpal API ("Full" is called "fast" there).
API_CHARGE_MODES = {
    "eco": "eco",
    "full": "fast",
    "solar": "solar",
    "smart": "smart",
}


class EnpalApiWallboxClient(WallboxApiClient):
    """Wallbox control through the official Enpal API.

    Same method surface as :class:`WallboxApiClient`, so switch, select and
    buttons work unchanged, but without the Blazor page: every action is one
    request on the shared API session. A rejected request
    raises ``HomeAssistantError`` so the UI shows it. An accepted request is
    followed up in the background; if the change does not show up in the
    value stream in time, a warning is logged.
    """

    def __init__(self, hass: HomeAssistant, api_client, verify_timeout: float = 60,
                 verify_interval: float = 2):
        super().__init__(hass)
        self._api = api_client
        self._verify_timeout = verify_timeout
        self._verify_interval = verify_interval
        # Follow-up check per stream key; a newer action on the same value
        # replaces the check of the previous one.
        self._verify_tasks: dict[str, asyncio.Task] = {}

    async def close(self) -> None:
        """Stop pending checks; the API session belongs to the config entry."""
        tasks = list(self._verify_tasks.values())
        self._verify_tasks.clear()
        for task in tasks:
            task.cancel()

    async def _call(self, action_name: str, request, verify=None) -> bool:
        from .api.enpal_api_client import EnpalApiError, WallboxError

        try:
            await request()
        except WallboxError as err:
            _LOGGER.warning("[Enpal API] Wallbox %s rejected by the box: %s", action_name, err)
            raise HomeAssistantError(
                f"Wallbox {action_name} failed ({err.code})"
                + (f": {err.message}" if err.message else "")
            ) from err
        except EnpalApiError as err:
            _LOGGER.warning("[Enpal API] Wallbox %s failed: %s", action_name, err)
            raise HomeAssistantError(f"Wallbox {action_name} failed: {err}") from err
        _LOGGER.info("[Enpal API] Wallbox %s accepted", action_name)
        if verify is not None:
            key, expected, predicate = verify
            previous = self._verify_tasks.pop(key, None)
            if previous is not None:
                previous.cancel()
            task = self._hass.async_create_background_task(
                self._verify(action_name, key, expected, predicate),
                f"enpal_wallbox_verify_{action_name}",
            )
            self._verify_tasks[key] = task
            task.add_done_callback(functools.partial(self._forget_verify, key))
        return True

    def _forget_verify(self, key: str, task: asyncio.Task) -> None:
        if self._verify_tasks.get(key) is task:
            del self._verify_tasks[key]

    async def _verify(self, action_name: str, key: str, expected: str, predicate) -> bool:
        """Warn when an accepted change does not reach the value stream."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._verify_timeout
        while True:
            value = self._api.raw_value(key) or {}
            current = value.get("value") if value.get("status", "available") == "available" else None
            if current is not None and predicate(str(current).lower()):
                return True
            if loop.time() >= deadline:
                _LOGGER.warning(
                    "[Enpal API] Wallbox %s was accepted, but %s does not show %s after %.0fs "
                    "(current: %s)",
                    action_name, key, expected, self._verify_timeout, current,
                )
                return False
            await asyncio.sleep(self._verify_interval)

    @staticmethod
    def _ui_mode(value: str) -> str:
        from .const import WALLBOX_LEGACY_MODE_MAP

        return WALLBOX_LEGACY_MODE_MAP.get(value, value)

    async def _set_mode(self, ui_mode: str) -> bool:
        api_mode = API_CHARGE_MODES[ui_mode]
        return await self._call(
            f"set {ui_mode}",
            lambda: self._api.set_charge_mode(api_mode),
            (API_MODE_KEY, ui_mode, lambda current: self._ui_mode(current) == ui_mode),
        )

    async def start_charging(self) -> bool:
        return await self._call(
            "start", self._api.start_charging,
            (API_STATUS_KEY, "charging", lambda current: current == "charging"),
        )

    async def stop_charging(self) -> bool:
        return await self._call(
            "stop", self._api.stop_charging,
            (API_STATUS_KEY, "not charging", lambda current: current != "charging"),
        )

    async def set_mode_eco(self) -> bool:
        return await self._set_mode("eco")

    async def set_mode_solar(self) -> bool:
        return await self._set_mode("solar")

    async def set_mode_full(self) -> bool:
        return await self._set_mode("full")

    async def set_mode_smart(self) -> bool:
        return await self._set_mode("smart")

    async def get_status(self) -> Optional[dict]:
        """Mode and status in the format of the Blazor client.

        Feeds the fallback wallbox sensors when the stream does not carry the
        mode/status keys (the stream keys are preferred by sensor.py).
        """
        from .api.enpal_api_client import EnpalApiError

        try:
            mode = await self._api.get_charge_mode()
        except EnpalApiError as err:
            _LOGGER.debug("[Enpal API] Wallbox charge mode not available: %s", err)
            return None
        value = self._api.raw_value(API_STATUS_KEY) or {}
        status = value.get("value") if value.get("status", "available") == "available" else None
        return {
            "success": True,
            "mode": mode,
            "status": str(status).lower() if status is not None else None,
        }
