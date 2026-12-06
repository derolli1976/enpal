#
# Home Assistant Custom Component: Enpal Webparser
#
# File: utils.py
#
# Description:
#   Shared utility functions for the Enpal Webparser integration.
#   Provides helpers for parsing, ID generation, unit normalization, and more.
#
# Author:       Oliver Stock (github.com/derolli1976)
# License:      MIT
# Repository:   https://github.com/derolli1976/enpal
#
# Compatible with Home Assistant Core 2024.x and later.
#
# See README.md for setup and usage instructions.
#

import logging
import re
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup, Tag

from .const import (
    DEFAULT_UNITS,
    DEVICE_CLASS_OVERRIDES,
    ENPAL_TIMESTAMP_FORMAT,
    LEGACY_GROUP_CHOICES,
    SENSOR_KEY_ALIASES,
    UNIT_DEVICE_CLASS_MAP,
)

_LOGGER = logging.getLogger(__name__)

# --- Inverter System State Bit-Definitionen ---
# Fallback labels (Huawei "State 1" register) for blobs that carry no per-bit
# labels, e.g. the bitfield synthesized by the InfluxDB client.
INV_BITS = [
    (0, "Standby"),
    (1, "Grid-connected"),
    (2, "Grid-connected normally"),
    (3, "Grid derating (power rationing)"),
    (4, "Grid derating (internal cause)"),
    (5, "Normal stop"),
    (6, "Stop due to faults"),
    (7, "Stop due to power rationing"),
    (8, "Shutdown"),
    (9, "Spot check"),
]

# Used to detect and parse the inverter system state string.
INV_STATE_RE = re.compile(
    r"(?:State\s*)?Decimal\s*[:=]\s*(\d+)\s*Bits\s*[:=]\s*([01]{2,})",
    re.IGNORECASE | re.DOTALL,
)

# Per-bit labels inside the blob: "Bit 3: Positive load power: ✓".
INV_BIT_LABEL_RE = re.compile(r"Bit\s+(\d+)\s*:\s*(.+?)\s*:\s*[✓✗]")

# The blob labels for these Huawei bits are longer than the entity labels used
# since the first release; normalize them so existing entity ids keep working.
_HISTORIC_BIT_LABELS = {
    "grid connection with derating due to power rationing":
        "Grid derating (power rationing)",
    "grid connection with derating due to internal causes of the solar inverter":
        "Grid derating (internal cause)",
}


def parse_inverter_state_bits(raw_text: str) -> List[Tuple[int, str]]:
    """Extract the vendor-specific per-bit labels from a system-state blob.

    Returns (bit index, label) pairs, normalized to the historic Huawei
    labels where they differ, or an empty list if the blob carries none.
    """
    bits: List[Tuple[int, str]] = []
    for m in INV_BIT_LABEL_RE.finditer(raw_text or ""):
        label = m.group(2).strip()
        label = _HISTORIC_BIT_LABELS.get(label.lower(), label)
        bits.append((int(m.group(1)), label))
    return bits


def expand_inverter_system_state(group: str, raw_text: str, timestamp_iso: Optional[str]) -> List[Dict[str, Any]]:
    """
    Builds multiple sensors from 'system_state' binary sensor.
    """
    out: List[Dict[str, Any]] = []
    m = INV_STATE_RE.search(raw_text or "")
    if not m:
        # Leave a compact version if regex not matched to keep sensor available.
        compact = (raw_text or "")[:240]
        out.append({
            "name": friendly_name(group, "System state (compact)"),
            "value": compact,
            "unit": None,
            "device_class": None,
            "enabled": True,
            "enpal_last_update": timestamp_iso,
            "group": group,
        })
        _LOGGER.debug("[Enpal] INV split: regex not matched, created compact sensor only (group=%s)", group)
        return out

    dec = m.group(1)
    bitstr = m.group(2).strip()

    # Vendor-specific bit labels from the blob itself (Huawei and Sungrow
    # expose different registers); fall back to the Huawei set for blobs
    # without labels.
    inv_bits = parse_inverter_state_bits(raw_text) or INV_BITS

    # Decimals as separate sensor
    out.append({
        "name": friendly_name(group, "System state decimal"),
        "value": dec,
        "unit": None,
        "device_class": None,
        "enabled": True,
        "enpal_last_update": timestamp_iso,
        "group": group,
    })

    # Flags as summary sensor
    set_flags: List[str] = []
    # LSB right: idx 0 = right border
    for idx, label in inv_bits:
        active = (idx < len(bitstr)) and (bitstr[-(idx + 1)] == "1")
        if active:
            set_flags.append(label)
    summary = ", ".join(set_flags) if set_flags else "None"
    out.append({
        "name": friendly_name(group, "System state flags"),
        "value": summary[:240],
        "unit": None,
        "device_class": None,
        "enabled": True,
        "enpal_last_update": timestamp_iso,
        "group": group,
    })

    # Ech individual flag as separate sensor
    for idx, label in inv_bits:
        active = (idx < len(bitstr)) and (bitstr[-(idx + 1)] == "1")
        out.append({
            "name": friendly_name(group, f"System state: {label}"),
            "value": "on" if active else "off",
            "unit": None,
            "device_class": None,  # no binary_sensor here, just a regular sensor with on/off
            "enabled": True,
            "enpal_last_update": timestamp_iso,
            "group": group,
        })

    _LOGGER.debug("[Enpal] INV split created %d sensors for group=%s", len(out), group)
    return out


@lru_cache(maxsize=4096)
def make_id(name: str) -> str:
    """Generate a Home Assistant-friendly unique id from a name.

    Result is cached because this is called very frequently (for every sensor
    on every coordinator update) and the set of input names is small and
    bounded by the sensors the Enpal box exposes.
    """
    name = name.lower()
    name = re.sub(r"[^\w]+", "_", name)
    return name.strip("_")


# Matches the firmware string in the sidebar of every page of the box, e.g.
# "Solar Rel. 8.46.4-355926 (21.05.2025)" -> "8.46.4" (up to ~8.52) or
# "Smart Energy Manager 8.53.2-1255764 (02.12.2026)" -> "8.53.2" (8.53+).
# The product name alone (page title, heading) carries no digits and does not
# match.
FIRMWARE_VERSION_RE = re.compile(
    r"(?:Solar\s+Rel\.|Smart\s+Energy\s+Manager)\s*([0-9]+(?:\.[0-9]+)+)",
    re.IGNORECASE,
)

# Product name on the start page of the box (title and main heading).
ENPAL_PRODUCT_NAME = "Smart Energy Manager"


def is_enpal_web_page(html: Optional[str]) -> bool:
    """Whether a page belongs to the web interface of an Enpal Box.

    Recognises the start page (title/heading "Smart Energy Manager"), the
    firmware line of the sidebar that every page shows, and the heading of
    the deviceMessages page of older firmware.
    """
    if not html:
        return False
    if FIRMWARE_VERSION_RE.search(html):
        return True
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    if title == ENPAL_PRODUCT_NAME:
        return True
    for heading in soup.find_all("h1"):
        text = heading.get_text(" ", strip=True)
        if text == ENPAL_PRODUCT_NAME or (
            text == "Device Messages" and "m-3" in (heading.get("class") or [])
        ):
            return True
    return False


def parse_firmware_version(html: Optional[str]) -> Optional[str]:
    """Extract the Enpal firmware version from any page of the box.

    Returns the dotted version string (e.g. "8.46.4") or None if not found.
    """
    if not html:
        return None
    match = FIRMWARE_VERSION_RE.search(html)
    if not match:
        return None
    return match.group(1)


def firmware_supports_websocket(
    version: Optional[str],
    min_version: Tuple[int, int] = (8, 50),
) -> Optional[bool]:
    """Check whether a firmware version supports WebSocket mode.

    Compares the (major, minor) part of ``version`` against ``min_version``.
    Returns True/False, or None if the version could not be parsed.
    """
    if not version:
        return None
    parts = version.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return None
    return (major, minor) >= min_version


def is_strict_number(s: str) -> bool:
    s2 = s.strip().replace(',', '.')
    return bool(re.fullmatch(r'[-+]?\d+(\.\d+)?', s2))


def friendly_name(group: str, sensor: str) -> str:
    """Format a friendly sensor name with group context."""
    group_lower = group.lower()
    parts = sensor.split('.')
    label: List[str] = []
    skip_next = False

    for i, part in enumerate(parts):
        if i + 1 < len(parts) and re.fullmatch(r"[A-Z]", parts[i + 1]):
            label.append(f"{part} ({parts[i + 1]})")
            skip_next = True
        elif skip_next:
            skip_next = False
        else:
            label.append(part)

    full_label = ' '.join(label)
    return full_label if group_lower in full_label.lower() else f"{group}: {full_label}"


def get_numeric_value(value: str) -> str:
    """Extract the numeric portion of a string (supports float with dot or comma)."""
    match = re.search(r"[-+]?[0-9]*\.?[0-9]+", value.replace(',', '.'))
    return match.group(0) if match else value


def get_class_and_unit(
    value: str,
    unit_device_class_map: Dict[str, str],
) -> Tuple[Optional[str], Optional[str]]:
    """Detect the unit and device_class for a given value string."""
    value = value.strip()
    for unit, device_class in unit_device_class_map.items():
        if value.endswith(unit):
            # Only treat the trailing characters as a unit if the part in front
            # of it is actually numeric. Otherwise status strings like
            # "SuspendedEV" (ends with "V") would be misread as a voltage value.
            prefix = value[: len(value) - len(unit)].strip()
            if prefix and is_strict_number(prefix):
                return unit, device_class
    return None, None


def normalize_value_and_unit(
    value_raw: str,
    unit: Optional[str],
    device_class: Optional[str],
    default_units: Dict[str, str],
) -> Tuple[str, Optional[str]]:
    """
    Normalize the value and unit:
      - Convert Wh to kWh if necessary.
      - Fallback to default unit if unit is missing but device_class is known.
    Returns: value (str), unit (str or None)
    """

    # determine if the context is suggesting a numeric value
    numeric_device_classes = {
        "energy", "power", "voltage", "current", "temperature",
        "frequency", "battery", "humidity", "pressure"
    }
    numeric_context = (unit is not None) or (device_class in numeric_device_classes) or is_strict_number(value_raw)

    if not numeric_context:
        # not a numeric context, return raw value and no unit
        return value_raw, None

    value_clean = get_numeric_value(value_raw)
    unit_out = unit

    # convert Wh to kWh if applicable
    if unit == "Wh":
        try:
            value_clean = str(round(float(value_clean) / 1000, 3))
            unit_out = "kWh"
        except ValueError:
            pass

    # fallback to default unit if missing
    if device_class and not unit_out:
        unit_out = default_units.get(device_class)

    return value_clean, unit_out


def excluded_groups_from_options(options: Dict[str, Any]) -> List[str]:
    """Effective exclusion list for a config entry.

    Newer entries store "excluded_groups" directly. Older entries only carry
    the positive "groups" selection; groups the user could not have seen in
    that UI (added later, e.g. "ControlBox") must not count as deselected, so
    the fallback only excludes groups from the legacy choice list.
    """
    excluded = options.get("excluded_groups")
    if excluded is not None:
        return list(excluded)
    selected = options.get("groups") or []
    return [g for g in LEGACY_GROUP_CHOICES if g not in selected]


def parse_enpal_html_sensors(
    html: str,
    groups: List[str],
    excluded_groups: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Parse the HTML content and extract sensor data.

    Every card is parsed regardless of the group selection; groups are
    discovered dynamically from the card headers. Deselected groups only
    control the entity's registry default (``enabled``), so new groups
    introduced by a firmware update are active without reconfiguration.
    ``excluded_groups`` defaults to the groups missing from ``groups`` among
    the known defaults (backward-compatible call signature).
    """
    from .const import DEFAULT_GROUPS

    if excluded_groups is None:
        excluded_groups = [g for g in DEFAULT_GROUPS if g not in groups]

    soup = BeautifulSoup(html, 'html.parser')
    sensors: List[Dict[str, Any]] = []
    parsed_cards: List[str] = []
    disabled_cards: List[str] = []

    for card in soup.find_all("div", class_="card"):
        if not isinstance(card, Tag):
            continue

        group = extract_group_from_card(card)
        if not group:
            continue
        if group in excluded_groups:
            disabled_cards.append(group)

        card_sensors = parse_card_rows(card, group, excluded_groups)
        parsed_cards.append(f"{group}={len(card_sensors)}")
        sensors.extend(card_sensors)

    if not sensors:
        _LOGGER.warning(
            "[Enpal] No sensors parsed from %d bytes of HTML. Cards read: %s. "
            "Cards whose entities default to disabled: %s",
            len(html or ""),
            ", ".join(parsed_cards) or "none",
            ", ".join(disabled_cards) or "none",
        )
    else:
        _LOGGER.debug(
            "[Enpal] Parsed cards: %s. Disabled-by-default cards: %s",
            ", ".join(parsed_cards) or "none",
            ", ".join(disabled_cards) or "none",
        )

    # Calculate missing current sensors from power and voltage (I = P / U)
    sensors = add_calculated_current_sensors(sensors)

    return sensors


def extract_group_from_card(card: Tag) -> Optional[str]:
    """Reads the group name from a Card header (h2)."""
    h2_tag = card.find("h2")
    return h2_tag.text.strip() if h2_tag else None


def is_note_cell(cell: Tag) -> bool:
    """Whether a table cell is a "Notes" placeholder instead of a sensor value.

    Since firmware 8.51 the deviceMessages tables carry an extra "Notes" column.
    Rows whose reading is missing or invalid do not render a value/timestamp at
    all; instead a single note cell spans the remaining columns and contains
    diagnostic text such as "missing: The value has been cleared.".
    """
    classes = cell.get("class") or []
    return "pi-note-cell" in classes and cell.has_attr("colspan")


def parse_card_rows(card: Tag, group: str, excluded_groups: List[str]) -> List[Dict[str, Any]]:
    """Extracts sensors from a group."""
    rows = card.find_all("tr")[1:]  # assume first row == header
    sensor_list: List[Dict[str, Any]] = []
    notes_skipped = 0

    for row in rows:
        if not isinstance(row, Tag):
            continue

        cols = row.find_all("td")
        if len(cols) < 2:
            continue

        # No reading available for this sensor in this update - leave the
        # entity on its last known value instead of pushing the note text.
        if is_note_cell(cols[1]):
            notes_skipped += 1
            continue

        raw_name = SENSOR_KEY_ALIASES.get(cols[0].text.strip(), cols[0].text.strip())
        value_raw = cols[1].text.strip()
        timestamp_str = cols[2].text.strip() if len(cols) > 2 else None

        unit, device_class = get_class_and_unit(value_raw, UNIT_DEVICE_CLASS_MAP)
        value_clean, unit = normalize_value_and_unit(value_raw, unit, device_class, DEFAULT_UNITS)
        timestamp_iso = parse_timestamp(timestamp_str)

        sensor: Dict[str, Any] = {
            "name": friendly_name(group, raw_name),
            "value": value_clean,
            "unit": unit,
            "device_class": device_class,
            "enabled": group not in excluded_groups,
            "enpal_last_update": timestamp_iso,
            "group": group,  # Add group for later filtering
        }

        sensor_id = make_id(sensor["name"])
        if sensor_id in DEVICE_CLASS_OVERRIDES:
            sensor["device_class"] = DEVICE_CLASS_OVERRIDES[sensor_id]

        # Trigger if the raw value matches the bit pattern (Regex) OR
        # if it's very long and contains "Bits". Works independent of sensor name/ID.
        should_expand = False
        try:
            if isinstance(value_raw, str):
                if INV_STATE_RE.search(value_raw):
                    should_expand = True
                elif len(value_raw) > 200 and "Bits" in value_raw:
                    should_expand = True
        except Exception as ex:
            _LOGGER.debug("[Enpal] INV expand check failed: %s", ex)

        if should_expand:
            expanded = expand_inverter_system_state(group, value_raw, timestamp_iso)

            # Keep the original sensor: truncate its value so it's valid and retains its unique_id for compatibility.
            sensor["value"] = (value_raw or "")[:240]
            sensor_list.append(sensor)

            # Add the new split sensors (if any)
            if expanded:
                for exp in expanded:
                    exp["enabled"] = group not in excluded_groups
                sensor_list.extend(expanded)
                _LOGGER.debug(
                    "[Enpal] Expanded inverter state into %d sensors (group=%s, base=%s)",
                    len(expanded), group, raw_name
                )
            else:
                _LOGGER.debug("[Enpal] INV expand matched, but produced no extra sensors (group=%s)", group)
            continue

        sensor_list.append(sensor)

    if notes_skipped:
        _LOGGER.debug(
            "[Enpal] Group %s: %d of %d rows carry no reading and were skipped",
            group, notes_skipped, len(rows),
        )

    return sensor_list


def parse_timestamp(raw: Optional[str]) -> Optional[str]:
    """Converts a timestamp (i.g. 06.06.2025 08:42) to ISO-Format."""
    if not raw:
        return None
    try:
        dt = datetime.strptime(raw, ENPAL_TIMESTAMP_FORMAT)
        return dt.isoformat()
    except ValueError:
        return raw


def add_calculated_current_sensors(sensors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Calculate missing PowerSensor current sensors from power and voltage.
    
    Enpal boxes no longer provide Current.Phase.A/B/C sensors directly.
    This function calculates them using Ohm's law: I = P / U
    
    If the current sensors are already provided by the Enpal box, this function
    does nothing to avoid duplicates.
    
    Args:
        sensors: List of parsed sensors
        
    Returns:
        Updated sensor list with calculated current sensors added (if missing)
    """
    # First, check if current sensors already exist
    existing_current_sensors = set()
    for sensor in sensors:
        name = sensor.get("name", "")
        group = sensor.get("group", "")
        
        if group == "PowerSensor":
            sensor_id = make_id(name)
            # Check for existing current sensors
            if "current_phase_a" in sensor_id:
                existing_current_sensors.add("a")
            elif "current_phase_b" in sensor_id:
                existing_current_sensors.add("b")
            elif "current_phase_c" in sensor_id:
                existing_current_sensors.add("c")
    
    # If all current sensors already exist, skip calculation
    if len(existing_current_sensors) == 3:
        _LOGGER.debug(
            "[Enpal] PowerSensor current sensors already provided by Enpal box, skipping calculation"
        )
        return sensors
    
    # Find power and voltage values for each phase
    power_sensors = {}
    voltage_sensors = {}
    
    for sensor in sensors:
        name = sensor.get("name", "")
        group = sensor.get("group", "")
        
        # Only process PowerSensor group
        if group != "PowerSensor":
            continue
        
        # Generate a normalized ID from the name for matching
        sensor_id = make_id(name)
        
        # Collect power values (Power.AC.Phase.A/B/C)
        if "power_ac_phase_a" in sensor_id:
            power_sensors["a"] = sensor
        elif "power_ac_phase_b" in sensor_id:
            power_sensors["b"] = sensor
        elif "power_ac_phase_c" in sensor_id:
            power_sensors["c"] = sensor
        # Collect voltage values (Voltage.Phase.A/B/C)
        elif "voltage_phase_a" in sensor_id:
            voltage_sensors["a"] = sensor
        elif "voltage_phase_b" in sensor_id:
            voltage_sensors["b"] = sensor
        elif "voltage_phase_c" in sensor_id:
            voltage_sensors["c"] = sensor
    
    # Calculate current for each phase where both power and voltage are available
    calculated_count = 0
    for phase in ["a", "b", "c"]:
        # Skip if this phase's current sensor already exists
        if phase in existing_current_sensors:
            continue
            
        power_sensor = power_sensors.get(phase)
        voltage_sensor = voltage_sensors.get(phase)
        
        if not power_sensor or not voltage_sensor:
            continue
        # Enpal API mode keeps unavailable readings in the list (value None);
        # never derive a current from them.
        if not power_sensor.get("available", True) or not voltage_sensor.get("available", True):
            continue

        try:
            # Values are strings in HTML mode and numbers in Enpal API mode.
            power_str = get_numeric_value(str(power_sensor.get("value", "")))
            voltage_str = get_numeric_value(str(voltage_sensor.get("value", "")))
            
            if not power_str or not voltage_str:
                continue
                
            power_value = float(power_str)
            voltage_value = float(voltage_str)
            
            if voltage_value == 0:
                continue
            
            # Calculate current: I = P / U
            current_value = power_value / voltage_value
            
            # Create calculated current sensor
            phase_upper = phase.upper()
            current_sensor = {
                "name": f"PowerSensor: Current Phase ({phase_upper})",
                "value": str(round(current_value, 2)),
                "unit": "A",
                "device_class": "current",
                # Inherit the registry default from the source sensor so a
                # deselected PowerSensor group stays disabled.
                "enabled": power_sensor.get("enabled", True),
                "enpal_last_update": power_sensor.get("enpal_last_update") or voltage_sensor.get("enpal_last_update"),
                "group": "PowerSensor",
            }
            
            sensors.append(current_sensor)
            calculated_count += 1
            
        except (ValueError, ZeroDivisionError, TypeError) as e:
            _LOGGER.debug(
                "[Enpal] Could not calculate current for phase %s: %s",
                phase.upper(), e
            )
    
    if calculated_count > 0:
        _LOGGER.debug(
            "[Enpal] Calculated %d missing PowerSensor current sensor(s)",
            calculated_count
        )
    
    return sensors
