#
# Home Assistant Custom Component: Enpal Webparser
#
# File: entity_factory.py
#
# Description:
#   Entity factory and base classes for Enpal Webparser sensors.
#   Provides a flexible, testable way to create Home Assistant SensorEntity objects
#   from parsed sensor data dictionaries.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2026.10 and later.
#
# See README.md for setup and usage instructions.
#

from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, CoordinatorEntity
from homeassistant.helpers.restore_state import RestoreEntity

from .counter_guard import CONFIRM_SECONDS, CounterJumpGuard
from .devices import SUB_DEVICE_GROUPS, EnpalDeviceEntity, legacy_entity_id
from .last_known_data import STALE_KEY
from .utils import make_id
from .wallbox_api import WALLBOX_STATUS_UNIQUE_ID, wallbox_sensor_entity_id
from .const import ICON_MAP, NUMERIC_DEVICE_CLASSES, STATE_CLASS_OVERRIDES

import logging
import re
import time

_LOGGER = logging.getLogger(__name__)

# Numeric sensors default to the state class "measurement"; energy counters
# get their own state class (EnpalEnergySensor).
_MEASUREMENT_DEVICE_CLASSES = NUMERIC_DEVICE_CLASSES - {"energy"}


def _display_name(name: str, group: str) -> str:
    """Build a consistent display name with 'Group: Label' format.

    The internal *name* (used for unique_id generation) sometimes already
    contains the group word embedded (e.g. 'Current Wallbox Connector 1
    Phase (B)').  For display purposes we always want the canonical form
    'Wallbox: Current Connector 1 Phase (B)'.
    """
    group_lower = group.lower()

    # Already has a proper 'Group: ...' prefix → keep as-is
    if name.lower().startswith(group_lower + ":"):
        return name

    # Remove the embedded group word (case-insensitive, whole word)
    pattern = re.compile(r'\b' + re.escape(group) + r'\b', re.IGNORECASE)
    label = pattern.sub('', name).strip()
    # Collapse any double spaces left behind
    label = re.sub(r' {2,}', ' ', label).strip(': ')

    return f"{group}: {label}" if label else name


def _entity_name(display_name: str, group: str) -> str:
    """Entity name without the device, which Home Assistant puts in front.

    On a sub-device the group is the device: "Inverter: Power DC Total" on
    the inverter becomes "Power DC Total". Groups on the Enpal Box itself
    (Site Data, IoTEdgeDevice) keep their prefix, the device name does not
    say it.
    """
    prefix = f"{group.lower()}:"
    if group in SUB_DEVICE_GROUPS and display_name.lower().startswith(prefix):
        label = display_name[len(prefix):].strip()
        if label:
            return label
    return display_name


class EnpalBaseSensor(EnpalDeviceEntity, CoordinatorEntity, SensorEntity, RestoreEntity):
    """Generic Enpal sensor entity using the update coordinator."""

    def __init__(self, sensor: dict, coordinator: DataUpdateCoordinator):
        super().__init__(coordinator)
        self._restored_value = None
        self._sensor = sensor
        raw_name = sensor.get("name", "unknown")
        group = sensor.get("group", "")
        self._enpal_group = group
        display_name = _display_name(raw_name, group) if group else raw_name
        self._attr_name = _entity_name(display_name, group)
        self._attr_unique_id = make_id(raw_name)  # ID stays based on original name
        # Entity id as before 4.0.0: from the name with the group in front.
        self.entity_id = legacy_entity_id("sensor", display_name)
        self._attr_native_unit_of_measurement = sensor.get("unit")

        icon_key = make_id(sensor.get("name", ""))
        if icon_key in ICON_MAP:
            self._attr_icon = ICON_MAP[icon_key]


        device_class = sensor.get("device_class")
        if device_class and hasattr(SensorDeviceClass, device_class.upper()):
            self._attr_device_class = getattr(SensorDeviceClass, device_class.upper())
        else:
            self._attr_device_class = device_class
        
        # allow explicit state_class from sensor dict
        self._attr_state_class = self._sensor.get("state_class")

        # measurement state class for numeric sensors if not explicitly set
        if self._attr_state_class is None:
            if device_class in _MEASUREMENT_DEVICE_CLASSES or self._attr_native_unit_of_measurement in {"W","kW","V","A","Hz","°C","%"}:
                self._attr_state_class = "measurement"

        # custom overrides for state class if specified
        sensor_id = self._attr_unique_id
        if sensor_id in STATE_CLASS_OVERRIDES:
            self._attr_state_class = STATE_CLASS_OVERRIDES[sensor_id]

    @property
    def available(self) -> bool:
        # Enpal API mode flags readings the box reports as missing,
        # unsupported or not applicable. Those must show "unavailable" and
        # never fall back to a stale or zero value (phantom spikes in the
        # Energy dashboard). Other data sources never set the flag.
        return super().available and self._sensor.get("available", True)

    @property
    def native_value(self):
        value = self._sensor.get("value")
        # Fall back to the value restored from the last Home Assistant run
        # when the sensor is (temporarily) missing from the coordinator data,
        # e.g. right after a restart or while the sensor disappears from the
        # Enpal box output.
        if value is None:
            return self._restored_value
        return value

    @property
    def extra_state_attributes(self):
        return {
            "enpal_last_update": self._sensor.get("enpal_last_update")
        }

    def _handle_coordinator_update(self):
        for s in self.coordinator.data:
            if make_id(s.get("name", "")) == self._attr_unique_id:
                self._sensor = s
                break
        self._sensor_updated()
        self.async_write_ha_state()

    def _sensor_updated(self) -> None:
        """Hook for subclasses, called with the new sensor dict in place."""

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        # Restore the last known value so the entity does not become
        # "unavailable" after a restart before the first coordinator update,
        # and to bridge gaps when a sensor temporarily disappears.
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state not in (None, "unknown", "unavailable"):
            self._restored_value = last_state.state
        self._handle_coordinator_update()


# Wallbox sensors whose value must be forced to 0 when not actively charging.
# Works around an Enpal firmware bug where these values freeze after charging ends.
_WALLBOX_ZERO_OVERRIDE_IDS = {
    "power_wallbox_connector_1_charging",
    "current_wallbox_connector_1_phase_a",
    "current_wallbox_connector_1_phase_b",
    "current_wallbox_connector_1_phase_c",
}


def build_sensor_entity(
    sensor: dict,
    coordinator: DataUpdateCoordinator,
    use_wallbox: bool = False,
) -> SensorEntity:
    """
    Factory function: Builds the appropriate sensor entity.
    Extendable for special cases or subclasses.
    """
    if sensor.get("device_class") == "energy":
        return EnpalEnergySensor(sensor, coordinator)
    if use_wallbox and make_id(sensor.get("name", "")) in _WALLBOX_ZERO_OVERRIDE_IDS:
        return EnpalWallboxPowerSensor(sensor, coordinator)
    return EnpalBaseSensor(sensor, coordinator)


class EnpalWallboxPowerSensor(EnpalBaseSensor):
    """Wallbox power/current sensor that reports 0 when not charging.

    Works around an Enpal firmware bug where power and current values
    freeze at their last reading after a charging session ends.
    """

    def _known_not_charging(self) -> bool:
        """Whether the wallbox status says for sure that nothing is charging.

        A status that is missing, unavailable or unknown (startup, the box
        unreachable) says nothing: the box value stays.
        """
        status_state = self.hass.states.get(
            wallbox_sensor_entity_id(self.hass, WALLBOX_STATUS_UNIQUE_ID)
        )
        return status_state is not None and status_state.state not in (
            "charging", STATE_UNAVAILABLE, STATE_UNKNOWN,
        )

    @property
    def native_value(self):
        if self._known_not_charging():
            return 0
        return self._sensor.get("value")

    @property
    def extra_state_attributes(self):
        attrs = super().extra_state_attributes
        if self._known_not_charging():
            attrs["enpal_raw_value"] = self._sensor.get("value")
            attrs["enpal_zero_reason"] = "wallbox not charging"
        return attrs


class EnpalEnergySensor(EnpalBaseSensor):
    def __init__(self, sensor: dict, coordinator: DataUpdateCoordinator):
        super().__init__(sensor, coordinator)
        # Default: Energy counter is total_increasing
        self._attr_state_class = "total_increasing"
        # Allow explicit overrides
        sensor_id = self._attr_unique_id
        if sensor_id in STATE_CLASS_OVERRIDES:
            self._attr_state_class = STATE_CLASS_OVERRIDES[sensor_id]
        # Only counters are guarded; stored energy (battery level) moves freely.
        self._guard = (CounterJumpGuard(self._attr_native_unit_of_measurement)
                       if self._attr_state_class == "total_increasing" else None)

    def _sensor_updated(self) -> None:
        # A repeated last known value (failed update) is no new reading and
        # must not count towards confirming a held-back jump.
        if (self._guard is None or not self._sensor.get("available", True)
                or self._sensor.get(STALE_KEY)):
            return
        value = self._sensor.get("value")
        if value is None:
            return
        was_holding = self._guard.holding
        if not self._guard.update(value, time.monotonic()) and not was_holding:
            _LOGGER.warning(
                "[Enpal] %s: implausible jump from %s to %s %s held back; it is "
                "accepted only if it persists for %d s",
                self.entity_id, self._guard.accepted, value,
                self._attr_native_unit_of_measurement or "", CONFIRM_SECONDS)

    @property
    def native_value(self):
        if self._guard is not None and self._guard.holding:
            return self._guard.accepted
        return super().native_value

    @property
    def extra_state_attributes(self):
        attrs = super().extra_state_attributes
        if self._guard is not None and self._guard.holding:
            attrs["enpal_held_back_value"] = self._guard.rejected
        return attrs
