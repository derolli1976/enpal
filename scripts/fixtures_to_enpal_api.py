"""Translate the existing test fixtures into Enpal API "values" messages.

The Enpal API (custom integration interface) is not available on a real box
yet, so the API-mode tests run on fixtures derived from the captures we
already have:

* ``deviceMessages*.html`` -> one value per table row. The device type is
  taken from the card the row sits in, numbers and units are split apart.
  Rows that only carry a note (firmware 8.51) become ``missing`` values.
* ``websocket.json`` (Enpal data collector snapshot) -> one value per data
  point, device type from the collector's ``deviceClass``. This one is the
  important counter-check: the collector files some keys under a different
  device than the HTML page shows them.

Each key is emitted once, like the API does; later duplicates are dropped and
listed under ``duplicates`` so the tests can name them as expected gaps.

Usage (from the repository root):
    python scripts/fixtures_to_enpal_api.py
"""

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "custom_components" / "enpal_webparser" / "tests"
FIXTURES = TESTS / "fixtures"
OUT = FIXTURES / "enpal_api"

HTML_FIXTURES = [
    "deviceMessages.html",
    "deviceMessages851.html",
    "deviceMessagesHP.html",
    "deviceMessages_wallbox_850.html",
]

CARD_DEVICE_TYPES = {
    "Inverter": "inverter",
    "Battery": "battery",
    "Wallbox": "wallbox",
    "Heatpump": "heatpump",
    "PowerSensor": "powerSensor",
    "IoTEdgeDevice": "iotEdgeDevice",
    "ControlBox": "controlBox",
    "Site Data": "site",
}

COLLECTOR_DEVICE_TYPES = {
    "Inverter": "inverter",
    "Battery": "battery",
    "Wallbox": "wallbox",
    "Heatpump": "heatpump",
    "PowerSensor": "powerSensor",
    "IoTEdgeDevice": "iotEdgeDevice",
    "ControlBox": "controlBox",
}

# Units of the API schema. Anything else stays part of a string value.
API_UNITS = {
    "A", "mA", "V", "W", "Wh", "kW", "kWh", "Ah", "VA", "kVA", "kVAR", "Hz",
    "Percent", "Celsius", "Ohm", "KiloOhm", "MegaOhm", "Minutes",
}
PAGE_UNIT_TO_API = {"%": "Percent", "°C": "Celsius", "�C": "Celsius"}

DEFAULT_TS = "2026-01-01T12:00:00.000Z"
_NUMBER_UNIT_RE = re.compile(r"^([-+]?\d+(?:[.,]\d+)?)\s*(.*)$")


def _iso(ts):
    """Any timestamp of the fixtures -> yyyy-MM-ddTHH:mm:ss.fffZ."""
    if not ts:
        return DEFAULT_TS
    text = ts.replace(" ", " ").strip()
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            break
        except ValueError:
            continue
    else:
        m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?", text)
        if not m:
            return DEFAULT_TS
        dt = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        frac = (m.group(2) or ".0")[1:4].ljust(3, "0")
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + frac + "Z"
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _number(text):
    text = text.replace(",", ".")
    return int(text) if re.fullmatch(r"[-+]?\d+", text) else float(text)


def _split_page_value(raw):
    """'592W' -> (592, 'W'); '34%' -> (34, 'Percent'); 'running' -> ('running', None)."""
    m = _NUMBER_UNIT_RE.match(raw)
    if not m:
        return raw, None
    unit = m.group(2).strip()
    if not unit:
        return _number(m.group(1)), None
    unit = PAGE_UNIT_TO_API.get(unit, unit)
    if unit in API_UNITS:
        return _number(m.group(1)), unit
    return raw, None


def _emit(values, seen, duplicates, entry):
    if entry["key"] in seen:
        duplicates.append({"key": entry["key"], "deviceType": entry.get("deviceType")})
        return
    seen.add(entry["key"])
    values.append(entry)


def convert_html(path):
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    values, seen, duplicates = [], set(), []
    for card in soup.find_all("div", class_="card"):
        h2 = card.find("h2")
        group = h2.text.strip() if h2 else None
        if not group:
            continue
        device_type = CARD_DEVICE_TYPES.get(group)
        for row in card.find_all("tr")[1:]:
            cols = row.find_all("td")
            if len(cols) < 2:
                continue
            key = cols[0].text.strip()
            entry = {"key": key}
            if device_type:
                entry["deviceType"] = device_type
            classes = cols[1].get("class") or []
            if "pi-note-cell" in classes and cols[1].has_attr("colspan"):
                entry = {"status": "missing", **entry, "reason": "No reading in the source fixture."}
                _emit(values, seen, duplicates, entry)
                continue
            value, unit = _split_page_value(cols[1].text.strip())
            entry = {"status": "available", **entry, "value": value}
            if unit:
                entry["unit"] = unit
            entry["timestamp"] = _iso(cols[2].text.strip() if len(cols) > 2 else None)
            _emit(values, seen, duplicates, entry)
    return values, duplicates


def _collector_points(points, device_type, values, seen, duplicates):
    for key, point in (points or {}).items():
        entry = {"status": "available", "key": key}
        if device_type:
            entry["deviceType"] = device_type
        entry["value"] = point.get("value")
        unit = point.get("unit")
        if unit == "Celcius":
            unit = "Celsius"
        if unit and unit != "None":
            entry["unit"] = unit
        entry["timestamp"] = _iso(point.get("timeStampUtcOfMeasurement"))
        _emit(values, seen, duplicates, entry)


def convert_collector(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    values, seen, duplicates = [], set(), []
    for device in data.get("DeviceCollections", []):
        device_type = COLLECTOR_DEVICE_TYPES.get(device.get("deviceClass"))
        _collector_points(device.get("numberDataPoints"), device_type, values, seen, duplicates)
        _collector_points(device.get("textDataPoints"), device_type, values, seen, duplicates)
    # Site level values of the energy manager itself.
    _collector_points(data.get("numberDataPoints"), "site", values, seen, duplicates)
    _collector_points(data.get("textDataPoints"), "site", values, seen, duplicates)
    return values, duplicates


def _write(name, source, values, duplicates):
    OUT.mkdir(parents=True, exist_ok=True)
    doc = {
        "_comment": f"Generated by scripts/fixtures_to_enpal_api.py from {source}. Do not edit.",
        "type": "values",
        "values": values,
        "duplicates": duplicates,
    }
    target = OUT / name
    target.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{target.relative_to(ROOT)}: {len(values)} values, {len(duplicates)} duplicates")


def main():
    for name in HTML_FIXTURES:
        values, duplicates = convert_html(FIXTURES / name)
        _write(Path(name).stem + ".json", name, values, duplicates)
    values, duplicates = convert_collector(TESTS / "websocket.json")
    _write("collector.json", "websocket.json", values, duplicates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
