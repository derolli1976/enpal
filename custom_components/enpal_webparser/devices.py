#
# Home Assistant Custom Component: Enpal Webparser
#
# File: devices.py
#
# Description:
#   Device registry layout for the Enpal Box integration.
#   The Enpal Box is the main device. Inverter, battery, wallbox, heat pump
#   and power sensor are separate products reached through the box, so each
#   one gets its own device linked to the box via ``via_device`` (issue #192).
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2024.3 and later (device name translations).
#
# See README.md for setup and usage instructions.
#

import dataclasses
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import DOMAIN
from .runtime import entry_runtime

_LOGGER = logging.getLogger(__name__)

# Identifier of the main device. Kept from the original single-device layout
# so the device id and its area survive the split. Note: actions targeting
# the main device by device_id no longer reach entities that moved to a
# sub-device (via_device does not propagate targets like child devices do).
MAIN_DEVICE_ID = "enpal_device"
MAIN_DEVICE_NAME = "Enpal Box"

# Config entry title used before the rename to "Enpal Box".
LEGACY_ENTRY_TITLE = "Enpal Webparser"

# Sensor groups that represent a product of their own behind the Enpal Box,
# mapped to their device translation key. All other groups (Site Data,
# IoTEdgeDevice, ControlBox, ...) describe the box itself and stay on the
# main device.
GROUP_INVERTER = "Inverter"
GROUP_WALLBOX = "Wallbox"

SUB_DEVICE_GROUPS = {
    GROUP_INVERTER: "inverter",
    "Battery": "battery",
    GROUP_WALLBOX: "wallbox",
    "Heatpump": "heatpump",
    "PowerSensor": "power_sensor",
}


def _main_device_fields() -> dict:
    """Registry fields of the Enpal Box itself, as plain keyword arguments."""
    return {
        "identifiers": {(DOMAIN, MAIN_DEVICE_ID)},
        "name": MAIN_DEVICE_NAME,
        "manufacturer": "Enpal",
        # The box exposes no model designation. Explicitly None (instead of
        # omitting the key) so the registry drops the legacy "Webparser".
        "model": None,
    }


def main_device_info() -> DeviceInfo:
    """Return the device info of the Enpal Box itself."""
    return DeviceInfo(**_main_device_fields())


def _device_info_fields() -> frozenset:
    """Field names DeviceInfo accepts on the running Home Assistant.

    DeviceInfo is a TypedDict up to 2026.11 and a dataclass since 2026.12,
    which reports reading the TypedDict key sets as deprecated.
    """
    if dataclasses.is_dataclass(DeviceInfo):
        return frozenset(f.name for f in dataclasses.fields(DeviceInfo))
    return frozenset(DeviceInfo.__optional_keys__ | DeviceInfo.__required_keys__)


# Home Assistant 2026.8 deprecated DeviceInfo["via_device"] (identifier tuple)
# in favor of "via_device_id" (device registry id); "via_device" is removed in
# 2027.8. Older versions reject the unknown "via_device_id" key, so pick the
# key the running version supports.
SUPPORTS_VIA_DEVICE_ID = "via_device_id" in _device_info_fields()


def device_info_for_group(
    group: str | None, main_device_id: str | None = None
) -> DeviceInfo:
    """Return the device info for entities of the given sensor group.

    *main_device_id* is the device registry id of the Enpal Box. It is used
    for ``via_device_id`` on Home Assistant versions that support it.
    """
    key = SUB_DEVICE_GROUPS.get(group or "")
    if key is None:
        return main_device_info()
    # Build the fields first and create DeviceInfo once: since 2026.12 it is
    # a dataclass and item assignment is deprecated.
    fields: dict = {
        "identifiers": {(DOMAIN, f"{MAIN_DEVICE_ID}_{key}")},
        "translation_key": key,
    }
    if SUPPORTS_VIA_DEVICE_ID and main_device_id:
        fields["via_device_id"] = main_device_id
    else:
        fields["via_device"] = (DOMAIN, MAIN_DEVICE_ID)
    return DeviceInfo(**fields)


class EnpalDeviceEntity(Entity):
    """Entity attached to the Enpal Box or one of its sub-devices.

    Subclasses set ``_enpal_group``. The device info is built when Home
    Assistant registers the entity, because ``via_device_id`` needs the
    registry id of the Enpal Box, which is only known after setup.

    Names follow the Home Assistant standard (``has_entity_name``): the
    entity name leaves out the device, Home Assistant puts the device name
    in front. The entity ids stay those from before 4.0.0, see
    ``legacy_entity_id``.
    """

    _attr_has_entity_name = True
    _enpal_group: str | None = None

    @property
    def device_info(self) -> DeviceInfo:
        platform = getattr(self, "platform", None)
        config_entry = getattr(platform, "config_entry", None)
        runtime = entry_runtime(config_entry) if config_entry is not None else None
        main_device_id = runtime.main_device_id if runtime is not None else None
        return device_info_for_group(self._enpal_group, main_device_id)


def legacy_entity_id(domain: str, name: str) -> str:
    """Entity id of an entity that was named *name* before 4.0.0.

    Up to 3.x the names carried the device ("Inverter: Power DC Total") and
    Home Assistant built the entity id from them. With ``has_entity_name``
    it builds new ids from the device name, which it translates
    ("Wechselrichter"). Entities suggest this id instead, so new
    installations get the same ids as existing ones and the ids in the
    README stay valid. Home Assistant only uses the suggestion for a new
    registry entry: registered entities keep their id, including one the
    user changed.
    """
    return f"{domain}.{slugify(name)}"


def _sub_device_identifiers() -> set[tuple[str, str]]:
    return {(DOMAIN, f"{MAIN_DEVICE_ID}_{key}") for key in SUB_DEVICE_GROUPS.values()}


@callback
def async_setup_devices(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Register the main device and let new sub-devices inherit its area.

    Returns the device registry id of the Enpal Box.

    The main device is registered before the platforms are set up so that the
    ``via_device`` reference of the sub-devices always resolves.

    Before the split all entities lived on the main device and followed its
    area. A sub-device that is created for the first time (e.g. right after
    updating) copies the area of the Enpal Box once, so entities without an
    area of their own do not suddenly lose it. Later area changes by the user
    are left alone.
    """
    if entry.title == LEGACY_ENTRY_TITLE:
        _LOGGER.info("[Enpal] Renaming config entry title to '%s'", MAIN_DEVICE_NAME)
        hass.config_entries.async_update_entry(entry, title=MAIN_DEVICE_NAME)

    device_registry = dr.async_get(hass)
    main_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, **_main_device_fields()
    )
    sub_identifiers = _sub_device_identifiers()

    @callback
    def _async_inherit_area(event: Event) -> None:
        if event.data["action"] != "create":
            return
        device = device_registry.async_get(event.data["device_id"])
        if (
            device is None
            or device.area_id
            or device.via_device_id != main_device.id
            or not device.identifiers & sub_identifiers
        ):
            return
        parent = device_registry.async_get(main_device.id)
        if parent is None or parent.area_id is None:
            return
        _LOGGER.info(
            "[Enpal] Assigning area '%s' of the Enpal Box to new device %s",
            parent.area_id,
            device.id,
        )
        device_registry.async_update_device(device.id, area_id=parent.area_id)

    entry.async_on_unload(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _async_inherit_area)
    )
    return main_device.id
