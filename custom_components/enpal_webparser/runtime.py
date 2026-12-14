#
# Home Assistant Custom Component: Enpal Webparser
#
# File: runtime.py
#
# Description:
#   Runtime data of a loaded config entry (entry.runtime_data): the clients
#   and coordinators of one Enpal Box. Home Assistant removes it when the
#   entry is unloaded, so code outside setup and unload reads it with
#   entry_runtime().
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from homeassistant.config_entries import ConfigEntry

if TYPE_CHECKING:
    from homeassistant.const import Platform
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from .api import EnpalApiClient
    from .wallbox_api import WallboxApiClient


@dataclass
class EnpalRuntimeData:
    """Clients and coordinators of one loaded entry."""

    platforms: list[Platform]
    main_device_id: Optional[str] = None
    # Client of the data source (Enpal API, WebSocket, HTML or InfluxDB).
    api_client: Optional[EnpalApiClient] = None
    wallbox_client: Optional[WallboxApiClient] = None
    coordinator: Optional[DataUpdateCoordinator[Any]] = None
    # Only when the box does not report the wallbox mode/status itself.
    wallbox_coordinator: Optional[DataUpdateCoordinator[Any]] = None
    # Set by the sensor platform once the box delivers wallbox values; the
    # wallbox controls are created then (see wallbox_api.async_on_wallbox).
    wallbox_ready: bool = False


type EnpalConfigEntry = ConfigEntry[EnpalRuntimeData]


def entry_runtime(entry: ConfigEntry) -> Optional[EnpalRuntimeData]:
    """Runtime data of a loaded entry; None before setup and after unload."""
    return getattr(entry, "runtime_data", None)
