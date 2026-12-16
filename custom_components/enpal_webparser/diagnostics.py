#
# Home Assistant Custom Component: Enpal Webparser
#
# File: diagnostics.py
#
# Description:
#   Config entry diagnostics. Secrets (Enpal API PSK, InfluxDB token) are
#   always redacted. Values of the Enpal API are reported by key, status,
#   unit and device type only, so serial numbers and similar data stay out.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#

from typing import Any, Dict

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_PSK
from .runtime import entry_runtime

TO_REDACT = {CONF_PSK, "influx_token"}


def enpal_api_diagnostics(client) -> Dict[str, Any]:
    """Connection state and value overview of an Enpal API client."""
    last_error = client.last_error
    values = {}
    for key in sorted(client._raw):  # noqa: SLF001 - read-only snapshot
        raw = client.raw_value(key) or {}
        values[key] = {
            "status": raw.get("status", "available"),
            "unit": raw.get("unit"),
            "device_type": raw.get("deviceType"),
            "value_type": type(raw.get("value")).__name__ if "value" in raw else None,
            "timestamp": raw.get("timestamp"),
        }
    return {
        "host": client.host,
        "connected": client.is_connected(),
        "connections": client.connections,
        "auth_failures": client.auth_failures,
        "last_error": f"{type(last_error).__name__}: {last_error}" if last_error else None,
        "status_counts": client.status_counts(),
        "known_keys": client.known_keys,
        "sensor_count": len(client.sensors()),
        "values": values,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> Dict[str, Any]:
    runtime = entry_runtime(entry)
    result: Dict[str, Any] = {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
    }
    if runtime is None:  # not loaded (setup failed or entry disabled)
        return result
    # Only the Enpal API session; the other data sources have clients of
    # their own.
    from .api.enpal_api_client import EnpalLocalApiClient

    client = runtime.api_client
    if isinstance(client, EnpalLocalApiClient):
        result["enpal_api"] = enpal_api_diagnostics(client)
    coordinator = runtime.coordinator
    if coordinator is not None and coordinator.data:
        result["sensors"] = sorted(s.get("name", "") for s in coordinator.data)
    return result
