# pyright: reportIncompatibleVariableOverride=false
#
# Home Assistant Custom Component: Enpal Webparser
#
# File: sensor.py
#
# Description:
#   Home Assistant sensor platform for Enpal solar installations.
#   Parses data from the local Enpal HTML site and provides it as sensors.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# See README.md for setup and usage instructions.
#

from collections.abc import Callable
from datetime import date, datetime, timedelta
import logging
from typing import Optional

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .devices import GROUP_INVERTER, GROUP_WALLBOX, EnpalDeviceEntity
from .entity_factory import build_sensor_entity
from .last_known_data import MAX_STALE_INTERVALS, STALE_KEY, LastKnownData
from .runtime import EnpalConfigEntry
from .wallbox_api import (
    WALLBOX_MODE_UNIQUE_ID,
    WALLBOX_STATUS_UNIQUE_ID,
    wallbox_default_entity_id,
    wallbox_present,
    wallbox_signal,
)

from .utils import make_id

from .const import (
    DEFAULT_INTERVAL,
    DOMAIN,
    WALLBOX_MODE_SOURCE_CANDIDATES,
    WALLBOX_STATUS_SOURCE_CANDIDATES,
)

_LOGGER = logging.getLogger(__name__)


def _find_wallbox_source(data, configured, candidates):
    """Resolve which raw Wallbox sensor (make_id key) provides a value.

    Returns the configured key if present in the current coordinator data,
    otherwise the first matching auto-detect candidate, or ``None`` if neither
    is available (e.g. older firmware that does not expose the value).
    """
    available = {make_id(s.get("name", "")) for s in (data or [])}
    if configured and configured not in (None, "", "auto") and configured in available:
        return configured
    for candidate in candidates:
        if candidate in available:
            return candidate
    return None


def _wallbox_status_issue_id(entry: ConfigEntry) -> str:
    return f"wallbox_status_source_missing_{entry.entry_id}"


def _manage_wallbox_status_issue(hass, entry, data, status_source, data_source=None) -> None:
    """Surface a repairs issue when the wallbox status source can't be resolved.

    Only raised when the box actually exposes Wallbox-group sensors (so the data
    is there but the name did not match any auto-detect candidate). In that case
    the user can pick the correct sensor via the repair flow, which writes it to
    the ``wallbox_status_source`` option. Not raised in InfluxDB mode: the
    database only stores numeric series, the status string legitimately comes
    from the Blazor fallback there.
    """
    issue_id = _wallbox_status_issue_id(entry)
    has_wallbox_sensors = any(
        "wallbox" in make_id(s.get("name", "")) for s in (data or [])
    )
    if status_source is None and has_wallbox_sensors and data_source != "influxdb":
        _LOGGER.warning(
            "[Enpal] Wallbox enabled but no status source matched; raising repair issue"
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="wallbox_status_source_missing",
            data={"entry_id": entry.entry_id},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


def _wallbox_sensor_entities(hass: HomeAssistant, entry: EnpalConfigEntry,
                             data_source: str, interval: int) -> list:
    """Mode and status sensors of the wallbox; signals the wallbox platforms.

    Called once, when the box first delivers wallbox values.
    """
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    entities: list = []
    _LOGGER.info("[Enpal] Wallbox found, setting up the wallbox entities")

    # Firmware 8.50+: charge mode and connection state are part of the data
    # of the box (group "Wallbox"). Prefer those values from the main
    # coordinator and only fall back to polling the wallbox client (the
    # /wallbox page or the Enpal API) when the box does not expose them.
    mode_source = _find_wallbox_source(
        coordinator.data,
        entry.options.get("wallbox_mode_source"),
        WALLBOX_MODE_SOURCE_CANDIDATES,
    )
    status_source = _find_wallbox_source(
        coordinator.data,
        entry.options.get("wallbox_status_source"),
        WALLBOX_STATUS_SOURCE_CANDIDATES,
    )

    _manage_wallbox_status_issue(hass, entry, coordinator.data, status_source, data_source)

    wallbox_api_client = runtime.wallbox_client
    if mode_source or status_source:
        _LOGGER.info(
            "[Enpal] Wallbox mode and status from the %s data (mode=%s, status=%s)",
            data_source,
            mode_source,
            status_source,
        )
        if mode_source:
            entities.append(WallboxNativeModeSensor(coordinator, mode_source))
        if status_source:
            entities.append(WallboxNativeStatusSensor(coordinator, status_source))
    elif wallbox_api_client is None:
        _LOGGER.info("[Enpal] No wallbox status in the data and no wallbox control")
    else:
        _LOGGER.info(
            "[Enpal] Native wallbox status not found, polling the wallbox client"
        )
        wallbox_last_known = LastKnownData(
            "Wallbox status", interval * MAX_STALE_INTERVALS
        )

        async def async_wallbox_update():
            try:
                data = await wallbox_api_client.get_status()
                if data is None:
                    raise UpdateFailed("Wallbox API returned no data")
            except Exception as err:
                return wallbox_last_known.fallback(err)
            _LOGGER.debug("[Enpal] Wallbox status data: %s", data)
            return wallbox_last_known.store(data)

        wallbox_coordinator = DataUpdateCoordinator(
            hass,
            logger=_LOGGER,
            config_entry=entry,
            name="Wallbox Status",
            update_method=async_wallbox_update,
            update_interval=timedelta(seconds=interval),
        )

        runtime.wallbox_coordinator = wallbox_coordinator
        # Tied to the entry: cancelled when it is unloaded meanwhile.
        entry.async_create_background_task(
            hass, wallbox_coordinator.async_refresh(), "enpal_wallbox_status_refresh"
        )

        entities.extend([
            WallboxModeSensor(wallbox_coordinator),
            WallboxStatusSensor(wallbox_coordinator),
        ])

    # The wallbox controls (button, switch, select) follow.
    runtime.wallbox_ready = True
    async_dispatcher_send(hass, wallbox_signal(entry.entry_id))
    return entities


async def async_setup_entry(hass: HomeAssistant, entry: EnpalConfigEntry, async_add_entities: AddEntitiesCallback):
    # Prepared/validated by __init__ before any platform is registered.
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    interval = entry.options.get("interval", DEFAULT_INTERVAL)
    data_source = entry.options.get("data_source", "html")
    # One summary line on info level; the full list only on debug level (one
    # line per sensor on every (re)load flooded the log).
    _LOGGER.info("[Enpal] %d sensors available from %s", len(coordinator.data), data_source)
    if _LOGGER.isEnabledFor(logging.DEBUG):
        for sensor in coordinator.data:
            _LOGGER.debug("[Enpal]   Name: %s -> UID: %s", sensor["name"], make_id(sensor["name"]))

    # Track which sensor unique_ids we have already created so we can add new
    # ones dynamically when they appear in later coordinator updates.  Some
    # Enpal sensors (e.g. Energy.Consumption.Total.Lifetime) appear and
    # disappear intermittently and would otherwise never get an entity if they
    # were missing at startup.
    created_uids: set[str] = set()

    entities = []
    for sensor_dict in coordinator.data:
        _LOGGER.debug("[Enpal] Adding sensor entity: %s", sensor_dict["name"])
        created_uids.add(make_id(sensor_dict.get("name", "")))
        entities.append(build_sensor_entity(sensor_dict, coordinator))


    # The DC power source is selected inside the entity and re-tried on every
    # coordinator update: on firmware 8.51 the first fetch only carries the
    # pre-rendered Site Data card, the inverter sensors arrive a few seconds
    # later via WebSocket push (issue #177). Selecting the source once at
    # setup would therefore always miss them.
    total_energy = CumulativeEnergySensor(
        hass, coordinator, ["Inverter: Power DC Total (Huawei)"], interval
    )
    entities.append(total_energy)
    # Follows the total directly, independent of its (renamable) entity id.
    entities.append(DailyResetFromEntitySensor(hass, total_energy))

    if wallbox_present(coordinator.data):
        entities.extend(_wallbox_sensor_entities(hass, entry, data_source, interval))
    else:
        # Raised again once wallbox values arrive without a status source.
        ir.async_delete_issue(hass, DOMAIN, _wallbox_status_issue_id(entry))

    async_add_entities(entities)

    @callback
    def _async_add_new_sensors() -> None:
        """Add entities for sensors that appear after startup.

        Enpal sensors can appear/disappear between updates.  Whenever the
        coordinator reports a sensor we have not created an entity for yet,
        build and register it on the fly.  Existing entities keep their last
        value when a sensor temporarily disappears (handled in the entity).
        The wallbox entities follow once wallbox values arrive.
        """
        if not coordinator.data:
            return
        new_entities = []
        for sensor_dict in coordinator.data:
            uid = make_id(sensor_dict.get("name", ""))
            if not uid or uid in created_uids:
                continue
            created_uids.add(uid)
            _LOGGER.info("[Enpal] New sensor appeared, adding entity: %s", sensor_dict["name"])
            new_entities.append(build_sensor_entity(sensor_dict, coordinator))
        if not runtime.wallbox_ready and wallbox_present(coordinator.data):
            new_entities.extend(_wallbox_sensor_entities(hass, entry, data_source, interval))
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_sensors))


class CumulativeEnergySensor(EnpalDeviceEntity, SensorEntity, RestoreEntity):
    _enpal_group = GROUP_INVERTER
    # Driven by the coordinator listener; polling would only rewrite the state.
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, coordinator: DataUpdateCoordinator, sensor_names: list[str], interval_seconds: int):
        self.hass = hass
        self._attr_translation_key = "dc_energy_total"
        self._attr_unique_id = "cumulative_energy_produced_dc_kwh"
        # Entity id as before 4.0.0 ("Inverter: Energy produced total (DC)").
        self.entity_id = "sensor.inverter_energy_produced_total_dc"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_icon = "mdi:solar-power"
        self._coordinator = coordinator
        self._source_candidates = [make_id(name) for name in sensor_names]
        self._active_source_uid = None  # Will be determined from available sensors
        self._source_warning_logged = False
        self._fallback_interval_hours = interval_seconds / 3600
        self._last_update_time = None  # Track real elapsed time between updates
        self._value = None
        self._last_updated = None
        self._total_listeners: list[Callable[[float], None]] = []

    @property
    def native_value(self) -> StateType:
        return round(self._value or 0.0, 3)

    @callback
    def add_total_listener(self, listener: Callable[[float], None]) -> Callable[[], None]:
        """Call *listener* with the total after every update; returns the unsubscribe."""
        self._total_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._total_listeners:
                self._total_listeners.remove(listener)

        return _remove

    @callback
    def _write_state(self) -> None:
        self.async_write_ha_state()
        total = self.native_value
        for listener in list(self._total_listeners):
            listener(total)

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "last_updated": self._last_updated,
            "source_sensor": self._active_source_uid if self._active_source_uid else "Not determined"
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state and last_state.state not in (None, 'unknown', 'unavailable'):
            try:
                self._value = float(last_state.state)
                _LOGGER.info("[Enpal] Recovered Energy Value: %.3f kWh", self._value)
            except ValueError:
                self._value = 0.0
        else:
            self._value = 0.0
        self.async_on_remove(
            self._coordinator.async_add_listener(self._handle_coordinator_update)
        )

    def _select_source_uid(self, available_ids: set) -> str | None:
        """Pick the best DC power sensor from the currently available ids.

        Priority: explicit candidates (Huawei), then manufacturer-specific
        sensors (SMA, FoxESS, ...), then the generic sensor, then the
        calculated one as last resort.
        """
        for candidate in self._source_candidates:
            if candidate in available_ids:
                return candidate
        for uid in sorted(available_ids):
            if (uid.startswith("inverter_power_dc_total_")
                    and uid != "inverter_power_dc_total_calculated"):
                return uid
        if "inverter_power_dc_total" in available_ids:
            return "inverter_power_dc_total"
        if "inverter_power_dc_total_calculated" in available_ids:
            return "inverter_power_dc_total_calculated"
        return None

    def _handle_coordinator_update(self):
        if not self._coordinator.last_update_success:
            # No new data for longer than the last known values are kept
            # (the box is unreachable); the coordinator still holds the old
            # values. Nothing is known about the gap: accrue nothing and
            # restart the time base, like after a missing reading.
            self._last_update_time = None
            self._write_state()
            return

        # If we haven't determined the active source yet, find the first available one
        if self._active_source_uid is None:
            available_sensors = {make_id(s["name"]) for s in self._coordinator.data}
            self._active_source_uid = self._select_source_uid(available_sensors)

            if self._active_source_uid is None:
                # On firmware 8.51 the inverter sensors only arrive via
                # WebSocket push a few seconds after setup, so keep retrying
                # on every update but log the warning only once (issue #177).
                if not self._source_warning_logged:
                    self._source_warning_logged = True
                    _LOGGER.warning(
                        "[Enpal] No suitable DC power sensor found. Tried: %s. "
                        "Will keep looking on further updates",
                        ", ".join(self._source_candidates)
                    )
                self._write_state()
                return
            _LOGGER.info("[Enpal] Using DC power sensor: %s", self._active_source_uid)
        
        # Now process the update with the active source
        now = datetime.now()
        for sensor in self._coordinator.data:
            if make_id(sensor["name"]) == self._active_source_uid:
                if sensor.get(STALE_KEY):
                    # Last known value repeated after a failed update, no new
                    # reading: accrue nothing. The time base stays, so the
                    # next reading covers the time since the last one (at
                    # most the few intervals the last known values are kept);
                    # in push modes the next push follows within seconds.
                    break
                if not sensor.get("available", True) or sensor.get("value") is None:
                    # Enpal API mode: the reading is missing. Accrue nothing
                    # and restart the time base, otherwise the next reading
                    # would be multiplied by the whole gap (phantom spike).
                    self._last_update_time = None
                    break
                try:
                    power_watt = float(sensor["value"])

                    # Use actual elapsed time between updates instead of
                    # the configured interval.  In WebSocket mode, push
                    # updates can arrive much more frequently than the
                    # polling interval, which would otherwise multiply
                    # the energy by the wrong factor.
                    if self._last_update_time is not None:
                        elapsed_hours = (now - self._last_update_time).total_seconds() / 3600
                    else:
                        # First update after start/restore — use the
                        # configured interval as a reasonable fallback.
                        elapsed_hours = self._fallback_interval_hours

                    energy_kwh = power_watt * elapsed_hours / 1000
                    if self._value is None:
                        self._value = 0.0
                    self._value += energy_kwh
                    self._last_update_time = now
                    self._last_updated = now.isoformat()
                    _LOGGER.debug("[Enpal] +%.5f kWh (%.1fs elapsed) -> Total: %.3f kWh",
                                  energy_kwh, elapsed_hours * 3600, self._value)
                except Exception as e:
                    _LOGGER.warning("[Enpal] Error in energy calculation: %s", e)
                break
        self._write_state()

class DailyResetFromEntitySensor(EnpalDeviceEntity, SensorEntity, RestoreEntity):
    """Energy produced today, derived from the DC total sensor."""

    _enpal_group = GROUP_INVERTER
    # Driven by the total sensor; polling would only rewrite the state.
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, source: CumulativeEnergySensor):
        self.hass = hass
        self._attr_translation_key = "dc_energy_today"
        self._attr_unique_id = "daily_energy_produced_dc_kwh"
        # Entity id as before 4.0.0 ("Inverter: Energy produced today (DC)").
        self.entity_id = "sensor.inverter_energy_produced_today_dc"
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "kWh"
        self._attr_icon = "mdi:calendar-refresh"
        self._source = source
        self._today_start_value = None
        self._value = 0.0
        # The local day, not the one of the OS clock (often UTC in containers).
        self._last_reset = dt_util.now().date()

    @property
    def native_value(self) -> StateType:
        return round(self._value or 0.0, 3)

    @property
    def last_reset(self) -> datetime:
        """Local midnight of the current day (state class total)."""
        return dt_util.start_of_local_day(self._last_reset)

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "start_value": self._today_start_value if self._today_start_value is not None else "Not set"
        }

    async def async_added_to_hass(self):
        await RestoreEntity.async_added_to_hass(self)
        # Unsubscribe on removal; otherwise every reload leaves a listener
        # of the old instance behind.
        self.async_on_remove(self._source.add_total_listener(self._handle_total))
        last_state = await self.async_get_last_state()
        if last_state and last_state.state not in (None, 'unknown', 'unavailable'):
            try:
                self._value = float(last_state.state)
            except ValueError:
                _LOGGER.warning("[Enpal] Daily DC energy not restored: %s", last_state.state)
                return
            self._today_start_value = self._try_float(last_state.attributes.get("start_value"))
            restored_day = self._parse_last_reset(last_state.attributes.get("last_reset"))
            if restored_day is not None:
                self._last_reset = restored_day

    @staticmethod
    def _parse_last_reset(value) -> Optional[date]:
        """Day of a stored last_reset: an ISO datetime, or a date (before b10)."""
        if not value:
            return None
        parsed = dt_util.parse_datetime(str(value))
        if parsed is not None:
            # Written as local midnight with its offset: the date is the day.
            return parsed.date()
        return dt_util.parse_date(str(value))

    @staticmethod
    def _try_float(val):
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    @callback
    def _handle_total(self, new_total: float) -> None:
        today = dt_util.now().date()
        if self._today_start_value is None or self._last_reset != today:
            self._today_start_value = new_total
            self._last_reset = today
            self._value = 0.0
        else:
            self._value = max(new_total - self._today_start_value, 0)

        self.async_write_ha_state()


# Translation keys of the wallbox mode and status sensors. The polled and
# the native sensors share unique id, translation key and entity id.
_WALLBOX_SENSOR_TRANSLATION_KEYS = {
    WALLBOX_MODE_UNIQUE_ID: "charging_mode",
    WALLBOX_STATUS_UNIQUE_ID: "status",
}


class WallboxCoordinatorEntity(EnpalDeviceEntity, CoordinatorEntity, SensorEntity):
    _enpal_group = GROUP_WALLBOX

    def __init__(self, coordinator, unique_id, key):
        super().__init__(coordinator)
        self._attr_translation_key = _WALLBOX_SENSOR_TRANSLATION_KEYS[unique_id]
        self._attr_unique_id = unique_id
        self.entity_id = wallbox_default_entity_id(unique_id)
        self._key = key
        self._attr_icon = "mdi:ev-station"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> StateType:
        if self.coordinator.data:
            return self.coordinator.data.get(self._key)
        return None

class WallboxModeSensor(WallboxCoordinatorEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, WALLBOX_MODE_UNIQUE_ID, "mode")

class WallboxStatusSensor(WallboxCoordinatorEntity):
    def __init__(self, coordinator):
        super().__init__(coordinator, WALLBOX_STATUS_UNIQUE_ID, "status")


class WallboxNativeSensor(EnpalDeviceEntity, CoordinatorEntity, SensorEntity):
    """Wallbox sensor fed from the main /deviceMessages coordinator.

    Firmware 8.50+ exposes the wallbox charge mode and connection state on the
    deviceMessages page, so they do not require polling the wallbox client.
    The entity shares unique id, translation key and entity id with the
    polled wallbox sensor, so switch, select and buttons find it the same way.
    """

    _enpal_group = GROUP_WALLBOX

    def __init__(self, coordinator, unique_id, source_key, lower=False):
        super().__init__(coordinator)
        self._attr_translation_key = _WALLBOX_SENSOR_TRANSLATION_KEYS[unique_id]
        self._attr_unique_id = unique_id
        self.entity_id = wallbox_default_entity_id(unique_id)
        self._source_key = source_key
        self._lower = lower
        self._attr_icon = "mdi:ev-station"
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> StateType:
        for sensor in (self.coordinator.data or []):
            if make_id(sensor.get("name", "")) == self._source_key:
                value = sensor.get("value")
                if value is not None and self._lower:
                    return str(value).lower()
                return value
        return None


class WallboxNativeModeSensor(WallboxNativeSensor):
    def __init__(self, coordinator, source_key):
        super().__init__(coordinator, WALLBOX_MODE_UNIQUE_ID, source_key)


class WallboxNativeStatusSensor(WallboxNativeSensor):
    def __init__(self, coordinator, source_key):
        # Status is compared case-sensitively elsewhere (state == "charging"),
        # so normalize the raw value (e.g. "Charging") to lower case.
        super().__init__(coordinator, WALLBOX_STATUS_UNIQUE_ID, source_key, lower=True)

