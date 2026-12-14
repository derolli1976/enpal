"""Mapping of Enpal API values onto the shared sensor-dict format.

Pure functions without I/O so they can be tested in isolation. The goal is
parity with HTML/WebSocket mode: for the same key, the same group, name,
unique id, unit and device class must come out, otherwise users would lose
entity ids, history and Energy-dashboard statistics when switching the data
source.

Group resolution deliberately prefers the static ``SENSOR_KEY_GROUPS`` table
(derived from the /deviceMessages card layout) over the device type sent by
the box: Enpal's own device model files several keys under a different device
than the page shows them (e.g. the phase powers/voltages of the power sensor
and the site consumption counters under the inverter). The device type only
decides for keys the table does not know.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional

from ..const import (
    DEFAULT_UNITS,
    DEVICE_CLASS_OVERRIDES,
    OFFICIAL_KEY_GROUPS,
    SENSOR_KEY_ALIASES,
    SENSOR_KEY_GROUPS,
    UNIT_DEVICE_CLASS_MAP,
)
from ..utils import (
    INV_STATE_RE,
    add_calculated_current_sensors,
    expand_inverter_system_state,
    friendly_name,
    get_class_and_unit,
    is_strict_number,
    make_id,
    normalize_value_and_unit,
)

STATUS_AVAILABLE = "available"

# Device type of the API -> card group of the /deviceMessages page.
DEVICE_TYPE_GROUPS = {
    "inverter": "Inverter",
    "battery": "Battery",
    "wallbox": "Wallbox",
    "heatpump": "Heatpump",
    "powerSensor": "PowerSensor",
    "iotEdgeDevice": "IoTEdgeDevice",
    "controlBox": "ControlBox",
    "site": "Site Data",
}

# Same fallback as the WebSocket and InfluxDB clients.
FALLBACK_GROUP = "Uncategorized"

# API unit -> unit as the HTML page renders it. Anything else is passed
# through unchanged. "Celcius" is accepted as well: Enpal's data collector
# and InfluxDB use that spelling.
_UNIT_MAP = {
    "Percent": "%",
    "Celsius": "°C",
    "Celcius": "°C",
}

SYSTEM_STATE_KEY = "Inverter.System.State"

# Keys only the Enpal API sends that carry the same reading as a key of the
# web page. They share its entity: Battery.SerialNumber and
# SerialNumber.Battery both became "Batterie SerialNumber", the second as
# sensor.battery_serialnumber_2.
API_KEY_ALIASES = {
    "Battery.SerialNumber": "SerialNumber.Battery",
}


def resolve_group(raw_key: str, key: str, device_type: Optional[str]) -> str:
    """Card group for a key.

    Order: the box's own group where it differs from the old pages
    (``OFFICIAL_KEY_GROUPS``), raw key in the table, aliased key in the
    table, device type, fallback. The raw key must come first: ``Power.AC.Phase.A.Inverter``
    belongs to the inverter card while its alias ``Power.AC.Phase.A`` is the
    power-sensor row, and swapping the order would merge both entities.
    """
    return (
        OFFICIAL_KEY_GROUPS.get(raw_key)
        or SENSOR_KEY_GROUPS.get(raw_key)
        or SENSOR_KEY_GROUPS.get(key)
        or DEVICE_TYPE_GROUPS.get(device_type or "")
        or FALLBACK_GROUP
    )


def map_unit(unit: Optional[str]) -> Optional[str]:
    if not unit:
        return None
    return _UNIT_MAP.get(unit, unit)


def format_number(value: float) -> str:
    """Plain decimal text without float noise or exponent notation."""
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return str(int(value))
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _to_number(text: Any) -> Any:
    """Turn the normalized value text back into a number where possible."""
    if not isinstance(text, str) or not is_strict_number(text):
        return text
    cleaned = text.strip().replace(",", ".")
    try:
        number = float(cleaned)
    except ValueError:
        return text
    if math.isfinite(number) and number.is_integer() and "." not in cleaned:
        return int(number)
    return number


def _base_fields(name: str, group: str, timestamp: Optional[str],
                 raw_key: str) -> Dict[str, Any]:
    return {
        "name": name,
        "value": None,
        "unit": None,
        "device_class": None,
        "enpal_last_update": timestamp,
        "group": group,
        "raw_key": raw_key,
        "available": True,
    }


def _system_state_sensors(group: str, key: str, value: Any,
                          timestamp: Optional[str], raw_key: str) -> List[Dict[str, Any]]:
    """Base sensor plus the split sensors of the inverter system state.

    The state arrives either as the text blob of the device page or as a plain
    number; the number is turned into the same "Decimal/Bits" text the InfluxDB
    client synthesizes so the same split sensors emerge.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        decimal = int(value)
        text = f"Decimal: {decimal} Bits: {decimal:010b}"
    else:
        text = str(value)
    base = _base_fields(friendly_name(group, key), group, timestamp, raw_key)
    base["value"] = text[:240]
    out = [base]
    for expanded in expand_inverter_system_state(group, text, timestamp):
        expanded["raw_key"] = raw_key
        expanded["available"] = True
        out.append(expanded)
    return out


def unavailable_copies(previous: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copies of earlier sensor dicts flagged unavailable without a value."""
    return [dict(s, value=None, available=False) for s in previous]


def api_value_to_sensors(
    value: Dict[str, Any],
    previous: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Convert one operational value of the API into sensor dicts.

    Returns usually one dict, several for the inverter system state and none
    for values without a usable key. A value that is not ``available``
    (missing, unsupported, notApplicable, unknown) never becomes a 0: if the
    key was seen before, the earlier dicts come back flagged
    ``available=False``; a key that has never had a value yields nothing, so
    no entity is created with unknown unit and device class.
    """
    raw_key = value.get("key")
    if not isinstance(raw_key, str) or not raw_key or not raw_key[0].isalpha():
        return []

    if value.get("status", STATUS_AVAILABLE) != STATUS_AVAILABLE:
        return unavailable_copies(previous or [])

    raw_value = value.get("value")
    if raw_value is None or isinstance(raw_value, (dict, list)):
        return unavailable_copies(previous or [])

    key = API_KEY_ALIASES.get(raw_key, raw_key)
    key = SENSOR_KEY_ALIASES.get(key, key)
    group = resolve_group(raw_key, key, value.get("deviceType"))
    timestamp = value.get("timestamp") or None

    if key == SYSTEM_STATE_KEY or (
        isinstance(raw_value, str) and INV_STATE_RE.search(raw_value)
    ):
        return _system_state_sensors(group, key, raw_value, timestamp, raw_key)

    if isinstance(raw_value, bool):
        raw_value = int(raw_value)
    if isinstance(raw_value, (int, float)):
        if not math.isfinite(raw_value):
            return unavailable_copies(previous or [])
        value_text = format_number(raw_value)
    else:
        value_text = str(raw_value).strip()

    unit_raw = map_unit(value.get("unit"))
    if unit_raw is None:
        combined = value_text
    elif unit_raw in UNIT_DEVICE_CLASS_MAP:
        # The page renders known units glued to the number ("592W").
        combined = f"{value_text}{unit_raw}"
    else:
        # Units the integration has no mapping for (mA, VA, Ohm, Minutes, ...)
        # stay part of the text, exactly like on the page.
        combined = f"{value_text} {unit_raw}"

    unit, device_class = get_class_and_unit(combined, UNIT_DEVICE_CLASS_MAP)
    value_clean, unit = normalize_value_and_unit(combined, unit, device_class, DEFAULT_UNITS)

    sensor = _base_fields(friendly_name(group, key), group, timestamp, raw_key)
    # Numbers stay numbers, strings stay strings: version or serial texts
    # like "1.10" or "0123" must not turn into 1.1 or 123.
    sensor["value"] = _to_number(value_clean) if isinstance(raw_value, (int, float)) else value_clean
    sensor["unit"] = unit
    sensor["device_class"] = device_class
    uid = make_id(sensor["name"])
    if uid in DEVICE_CLASS_OVERRIDES:
        sensor["device_class"] = DEVICE_CLASS_OVERRIDES[uid]
    return [sensor]


def build_sensor_list(sensors_by_key: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Flatten the per-key sensors into the coordinator list.

    Duplicate unique ids keep their first occurrence, mirroring the InfluxDB
    client, unless only a later one has a value (two keys of one reading,
    see API_KEY_ALIASES). The calculated phase currents of the power sensor
    are added like in HTML mode.
    """
    sensors: List[Dict[str, Any]] = []
    index: Dict[str, int] = {}
    for entries in sensors_by_key.values():
        for sensor in entries:
            uid = make_id(sensor.get("name", ""))
            if not uid:
                continue
            if uid in index:
                kept = sensors[index[uid]]
                if kept.get("available") is False and sensor.get("available") is not False:
                    sensors[index[uid]] = sensor
                continue
            index[uid] = len(sensors)
            sensors.append(sensor)
    return add_calculated_current_sensors(sensors)
