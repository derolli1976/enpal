#
# Tests for Enpal Webparser - Enpal API value mapping (api/enpal_api_mapping.py)
#
# The most important property of the Enpal API data source: for the same
# value it must produce the same unique id, unit, device class and state
# class as HTML/WebSocket mode, otherwise users lose entity ids, history and
# Energy-dashboard statistics when they switch the data source.
#
# The API fixtures under fixtures/enpal_api/ are generated from the existing
# HTML and collector fixtures by scripts/fixtures_to_enpal_api.py.
#
# To run: pytest custom_components/enpal_webparser/tests/test_enpal_api_mapping.py
#

import json
from pathlib import Path

import pytest

from custom_components.enpal_webparser.api.enpal_api_mapping import (
    api_value_to_sensors,
    build_sensor_list,
    resolve_group,
)
from custom_components.enpal_webparser.const import (
    OFFICIAL_KEY_GROUPS,
    SENSOR_KEY_ALIASES,
    SENSOR_KEY_GROUPS,
)
from custom_components.enpal_webparser.entity_factory import (
    EnpalEnergySensor,
    build_sensor_entity,
)
from custom_components.enpal_webparser.utils import (
    friendly_name,
    make_id,
    parse_enpal_html_sensors,
)

FIXTURES = Path(__file__).parent / "fixtures"
API_FIXTURES = FIXTURES / "enpal_api"


class _Coordinator:
    """Minimal stand-in; the entities only read attributes in __init__."""

    data = []
    last_update_success = True

    def async_add_listener(self, *args, **kwargs):  # pragma: no cover
        return lambda: None


def _api_sensors(fixture: str):
    doc = json.loads((API_FIXTURES / fixture).read_text(encoding="utf-8"))
    by_key = {}
    for value in doc["values"]:
        sensors = api_value_to_sensors(value, by_key.get(value["key"]))
        if sensors:
            by_key[value["key"]] = sensors
    return build_sensor_list(by_key)


def _html_sensors(fixture: str):
    html = (FIXTURES / fixture).read_text(encoding="utf-8")
    return parse_enpal_html_sensors(html)


def _by_id(sensors):
    return {make_id(s["name"]): s for s in sensors}


def _entity_traits(sensor):
    entity = build_sensor_entity(sensor, _Coordinator())
    device_class = entity._attr_device_class
    return (
        entity._attr_native_unit_of_measurement,
        getattr(device_class, "value", device_class),
        entity._attr_state_class,
        type(entity).__name__,
    )


# ---------------------------------------------------------------------------
# Parity HTML mode <-> Enpal API mode
# ---------------------------------------------------------------------------

# Entities that exist in HTML mode but not in API mode, and vice versa. All
# of them stem from the card layout of firmware < 8.51:
# * keys shown in two cards (inverter and power sensor/battery); the API
#   sends each key once, so only one entity can be fed;
# * Power.Factor/Power.Reactive moved from the inverter to the power sensor
#   card with 8.51. The group table follows the 8.51 layout because the API
#   ships with newer firmware.
EXPECTED_GAPS = {
    "deviceMessages.html": {
        "only_html": {
            # Inverter card on 8.50; the API puts both on the battery
            # (energy_battery_*_lifetime), like the 8.53 page.
            "inverter_energy_battery_charge_lifetime",
            "inverter_energy_battery_discharge_lifetime",
            "battery_setting_charge_from_grid",
            "inverter_mode_forcible_charge_discharge",
            "inverter_power_ac_phase_a",
            "inverter_power_ac_phase_b",
            "inverter_power_ac_phase_c",
            "inverter_power_battery_charge_discharge",
            "inverter_power_battery_charge_max",
            "inverter_power_factor",
            "inverter_power_reactive",
            "inverter_voltage_phase_a",
            "inverter_voltage_phase_b",
            "inverter_voltage_phase_c",
        },
        "only_api": {
            "energy_battery_charge_lifetime",
            "energy_battery_discharge_lifetime",
            "powersensor_power_factor",
            "powersensor_power_reactive",
        },
    },
    "deviceMessages851.html": {"only_html": set(), "only_api": set()},
    "deviceMessagesHP.html": {
        "only_html": {
            # Inverter card on 8.50; the API puts both on the battery
            # (energy_battery_*_lifetime), like the 8.53 page.
            "inverter_energy_battery_charge_lifetime",
            "inverter_energy_battery_discharge_lifetime",
            "inverter_mode_forcible_charge_discharge",
            "inverter_power_ac_phase_a",
            "inverter_power_ac_phase_b",
            "inverter_power_ac_phase_c",
            "inverter_power_battery_charge_discharge",
            "inverter_power_battery_charge_max",
            "inverter_power_battery_discharge_max",
            "inverter_power_factor",
            "inverter_power_reactive",
            "inverter_voltage_phase_a",
            "inverter_voltage_phase_b",
            "inverter_voltage_phase_c",
        },
        "only_api": {
            "energy_battery_charge_lifetime",
            "energy_battery_discharge_lifetime",
            "battery_mode_forcible_charge_discharge",
            "power_battery_charge_discharge",
            "power_battery_charge_max",
            "power_battery_discharge_max",
            "powersensor_power_factor",
            "powersensor_power_reactive",
        },
    },
    "deviceMessages_wallbox_850.html": {"only_html": set(), "only_api": set()},
}


@pytest.mark.parametrize("html_fixture", sorted(EXPECTED_GAPS))
def test_unique_ids_match_html_mode(html_fixture):
    html = _by_id(_html_sensors(html_fixture))
    api = _by_id(_api_sensors(Path(html_fixture).stem + ".json"))

    gaps = EXPECTED_GAPS[html_fixture]
    assert set(html) - set(api) == gaps["only_html"]
    assert set(api) - set(html) == gaps["only_api"]


@pytest.mark.parametrize("html_fixture", sorted(EXPECTED_GAPS))
def test_unit_device_and_state_class_match_html_mode(html_fixture):
    """Same id is not enough: a unit change breaks the long-term statistics."""
    html = _by_id(_html_sensors(html_fixture))
    api = _by_id(_api_sensors(Path(html_fixture).stem + ".json"))

    mismatches = {
        uid: (_entity_traits(html[uid]), _entity_traits(api[uid]))
        for uid in set(html) & set(api)
        if _entity_traits(html[uid]) != _entity_traits(api[uid])
    }
    assert mismatches == {}


def test_firmware_851_has_full_parity():
    html = _by_id(_html_sensors("deviceMessages851.html"))
    api = _by_id(_api_sensors("deviceMessages851.json"))
    assert set(html) == set(api)
    assert len(api) > 80


def test_values_match_html_mode_numerically():
    html = _by_id(_html_sensors("deviceMessages851.html"))
    api = _by_id(_api_sensors("deviceMessages851.json"))
    for uid, sensor in api.items():
        if isinstance(sensor["value"], (int, float)):
            assert float(html[uid]["value"]) == pytest.approx(sensor["value"]), uid


def test_collector_device_types_do_not_change_entity_ids():
    """The collector files some keys under another device than the page.

    Those keys must still end up in the group of the page, so the entity
    ids stay the same as in HTML/WebSocket mode.
    """
    doc = json.loads((API_FIXTURES / "collector.json").read_text(encoding="utf-8"))
    sensors = {}
    for value in doc["values"]:
        for sensor in api_value_to_sensors(value):
            sensors[value["key"]] = sensor
            break

    # The conflicts found in the collector snapshot: the collector files
    # these keys (also) under the inverter. Whichever device type the API
    # sends, the entity id must be the one of the page.
    conflicts = {
        "Energy.Consumption.Total.Day": "site_data_energy_consumption_total_day",
        "Power.AC.Phase.A": "powersensor_power_ac_phase_a",
        "Power.AC.Phase.B": "powersensor_power_ac_phase_b",
        "Power.AC.Phase.C": "powersensor_power_ac_phase_c",
        "Voltage.Phase.A": "powersensor_voltage_phase_a",
        "Voltage.Phase.B": "powersensor_voltage_phase_b",
        "Voltage.Phase.C": "powersensor_voltage_phase_c",
    }
    collector_types = {}
    for entry in doc["values"] + doc["duplicates"]:
        collector_types.setdefault(entry["key"], set()).add(entry.get("deviceType"))
    for key, expected_uid in conflicts.items():
        assert "inverter" in collector_types[key], key
        for device_type in collector_types[key]:
            sensor = _one({"status": "available", "key": key, "value": 1,
                           "unit": "W", "deviceType": device_type,
                           "timestamp": "2026-03-01T10:00:00.000Z"})
            assert make_id(sensor["name"]) == expected_uid, (key, device_type)

    # In general: every key the group tables know lands in that group; the
    # box's own groups (firmware 8.53) come first.
    for key, sensor in sensors.items():
        alias = SENSOR_KEY_ALIASES.get(key, key)
        expected = (OFFICIAL_KEY_GROUPS.get(key) or SENSOR_KEY_GROUPS.get(key)
                    or SENSOR_KEY_GROUPS.get(alias))
        if expected:
            assert sensor["group"] == expected, key
            assert sensor["name"] == friendly_name(expected, alias)


# ---------------------------------------------------------------------------
# Single value mapping
# ---------------------------------------------------------------------------

def _one(value, **kwargs):
    sensors = api_value_to_sensors(value, **kwargs)
    assert len(sensors) == 1
    return sensors[0]


def test_group_resolution_order():
    # Raw key first: the ".Inverter" variant belongs to the inverter card,
    # its alias target to the power sensor.
    assert resolve_group("Power.AC.Phase.A.Inverter", "Power.AC.Phase.A", "inverter") == "Inverter"
    assert resolve_group("Power.AC.Phase.A", "Power.AC.Phase.A", "inverter") == "PowerSensor"
    # Unknown keys: device type decides, then the fallback group.
    assert resolve_group("New.Key", "New.Key", "heatpump") == "Heatpump"
    assert resolve_group("New.Key", "New.Key", "site") == "Site Data"
    assert resolve_group("New.Key", "New.Key", None) == "Uncategorized"
    assert resolve_group("New.Key", "New.Key", "somethingNew") == "Uncategorized"


def test_alias_keeps_entity_id():
    sensor = _one({
        "status": "available", "key": "Power.AC.Phase.A.Inverter",
        "value": 812.5, "unit": "W", "deviceType": "inverter",
        "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert make_id(sensor["name"]) == "inverter_power_ac_phase_a"
    assert sensor["raw_key"] == "Power.AC.Phase.A.Inverter"


@pytest.mark.parametrize(
    "unit, value, expected_value, expected_unit, expected_class",
    [
        ("W", 1250.5, 1250.5, "W", "power"),
        ("kW", 3, 3, "kW", "power"),
        ("Wh", 7300, 7.3, "kWh", "energy"),  # converted like in HTML mode
        ("kWh", 1532.25, 1532.25, "kWh", "energy"),
        ("V", 231.4, 231.4, "V", "voltage"),
        ("A", 4.2, 4.2, "A", "current"),
        ("Hz", 50.01, 50.01, "Hz", "frequency"),
        ("Celsius", 21.5, 21.5, "°C", "temperature"),
        ("Celcius", 21.5, 21.5, "°C", "temperature"),
        ("Percent", 64, 64, "%", None),
    ],
)
def test_units(unit, value, expected_value, expected_unit, expected_class):
    sensor = _one({
        "status": "available", "key": "Some.New.Value", "value": value,
        "unit": unit, "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert sensor["value"] == pytest.approx(expected_value)
    assert isinstance(sensor["value"], (int, float))
    assert sensor["unit"] == expected_unit
    assert sensor["device_class"] == expected_class


@pytest.mark.parametrize("unit", ["mA", "Ah", "VA", "kVA", "kVAR", "Ohm", "KiloOhm", "MegaOhm", "Minutes"])
def test_units_without_mapping_stay_text_like_in_html_mode(unit):
    sensor = _one({
        "status": "available", "key": "Some.New.Value", "value": 12,
        "unit": unit, "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert sensor["value"] == f"12 {unit}"
    assert sensor["unit"] is None
    assert sensor["device_class"] is None


def test_battery_level_override():
    sensor = _one({
        "status": "available", "key": "Energy.Battery.Charge.Level", "value": 59,
        "unit": "Percent", "deviceType": "battery",
        "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert make_id(sensor["name"]) == "energy_battery_charge_level"
    assert sensor["device_class"] == "battery"
    assert sensor["unit"] == "%"


def test_string_value_stays_string():
    sensor = _one({
        "status": "available", "key": "Status.Wallbox.Connector.1",
        "value": "Charging", "deviceType": "wallbox",
        "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert sensor["value"] == "Charging"
    assert sensor["unit"] is None
    assert make_id(sensor["name"]) == "status_wallbox_connector_1"


def test_suspended_ev_is_not_a_voltage():
    sensor = _one({
        "status": "available", "key": "Status.Wallbox.Connector.1",
        "value": "SuspendedEV", "deviceType": "wallbox",
        "timestamp": "2026-03-01T10:00:00.000Z",
    })
    assert sensor["value"] == "SuspendedEV"
    assert sensor["device_class"] is None


def test_integer_and_float_types():
    assert _one({"status": "available", "key": "Some.Count", "value": 3,
                 "timestamp": "2026-03-01T10:00:00.000Z"})["value"] == 3
    value = _one({"status": "available", "key": "Some.Power", "value": 0.000012,
                  "unit": "W", "timestamp": "2026-03-01T10:00:00.000Z"})["value"]
    assert isinstance(value, float) and value == pytest.approx(0.000012)


def test_timestamp_and_available_flag():
    sensor = _one({
        "status": "available", "key": "Temperature.Battery", "value": 18.4,
        "unit": "Celsius", "deviceType": "battery",
        "timestamp": "2026-03-01T10:00:00.123Z",
    })
    assert sensor["enpal_last_update"] == "2026-03-01T10:00:00.123Z"
    assert sensor["available"] is True


# ---------------------------------------------------------------------------
# Status handling
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["missing", "unsupported", "notApplicable", "unknown"])
def test_not_available_never_becomes_zero(status):
    previous = api_value_to_sensors({
        "status": "available", "key": "Energy.Grid.Import.Lifetime",
        "value": 4711.5, "unit": "kWh", "deviceType": "inverter",
        "timestamp": "2026-03-01T10:00:00.000Z",
    })
    sensors = api_value_to_sensors(
        {"status": status, "key": "Energy.Grid.Import.Lifetime",
         "deviceType": "inverter", "reason": "test"},
        previous=previous,
    )
    assert len(sensors) == 1
    assert sensors[0]["available"] is False
    assert sensors[0]["value"] is None
    # Unit and device class stay so the entity keeps its statistics setup.
    assert sensors[0]["unit"] == "kWh"
    assert sensors[0]["device_class"] == "energy"
    assert sensors[0]["name"] == previous[0]["name"]


def test_not_available_without_history_creates_nothing():
    assert api_value_to_sensors({"status": "missing", "key": "Power.Grid.Export",
                                 "deviceType": "inverter", "reason": "test"}) == []


def test_unavailable_entity_reports_unavailable():
    sensor = _one({"status": "available", "key": "Power.DC.Total", "value": 3000,
                   "unit": "W", "deviceType": "inverter",
                   "timestamp": "2026-03-01T10:00:00.000Z"})
    entity = build_sensor_entity(dict(sensor, value=None, available=False), _Coordinator())
    assert entity.available is False
    entity = build_sensor_entity(sensor, _Coordinator())
    assert entity.available is True
    assert entity.native_value == 3000


def test_energy_counter_uses_energy_entity():
    sensor = _one({"status": "available", "key": "Energy.Grid.Export.Lifetime",
                   "value": 9876.5, "unit": "kWh", "deviceType": "inverter",
                   "timestamp": "2026-03-01T10:00:00.000Z"})
    assert isinstance(build_sensor_entity(sensor, _Coordinator()), EnpalEnergySensor)


@pytest.mark.parametrize("bad", [
    {"status": "available", "value": 1},
    {"status": "available", "key": "", "value": 1},
    {"status": "available", "key": 5, "value": 1},
    {"status": "available", "key": "1.Bad", "value": 1},
])
def test_invalid_keys_are_ignored(bad):
    assert api_value_to_sensors(bad) == []


def test_unknown_fields_are_ignored():
    sensor = _one({"status": "available", "key": "Power.DC.Total", "value": 1,
                   "unit": "W", "timestamp": "2026-03-01T10:00:00.000Z",
                   "somethingNew": {"nested": True}})
    assert sensor["value"] == 1


# ---------------------------------------------------------------------------
# Inverter system state
# ---------------------------------------------------------------------------

def test_system_state_number_is_expanded():
    sensors = api_value_to_sensors({
        "status": "available", "key": "Inverter.System.State", "value": 6,
        "deviceType": "inverter", "timestamp": "2026-03-01T10:00:00.000Z",
    })
    ids = {make_id(s["name"]): s for s in sensors}
    assert "inverter_system_state" in ids
    assert ids["inverter_system_state_decimal"]["value"] == "6"
    assert ids["inverter_system_state_grid_connected"]["value"] == "on"
    assert ids["inverter_system_state_standby"]["value"] == "off"


def test_system_state_blob_is_expanded_like_html():
    blob = "Decimal: 2 Bits: 0000000010"
    sensors = api_value_to_sensors({
        "status": "available", "key": "Inverter.System.State", "value": blob,
        "deviceType": "inverter", "timestamp": "2026-03-01T10:00:00.000Z",
    })
    ids = {make_id(s["name"]) for s in sensors}
    assert {"inverter_system_state", "inverter_system_state_flags"} <= ids


def test_system_state_missing_marks_all_split_sensors():
    previous = api_value_to_sensors({
        "status": "available", "key": "Inverter.System.State", "value": 6,
        "deviceType": "inverter", "timestamp": "2026-03-01T10:00:00.000Z",
    })
    sensors = api_value_to_sensors(
        {"status": "missing", "key": "Inverter.System.State", "reason": "x"},
        previous=previous,
    )
    assert len(sensors) == len(previous) > 3
    assert all(s["available"] is False for s in sensors)


# ---------------------------------------------------------------------------
# Sensor list
# ---------------------------------------------------------------------------

def test_calculated_currents_are_added_from_numbers():
    by_key = {}
    for phase, (power, voltage) in {"A": (460, 230), "B": (230, 230), "C": (0, 230)}.items():
        for key, value, unit in ((f"Power.AC.Phase.{phase}", power, "W"),
                                 (f"Voltage.Phase.{phase}", voltage, "V")):
            by_key[key] = api_value_to_sensors({
                "status": "available", "key": key, "value": value, "unit": unit,
                "deviceType": "powerSensor", "timestamp": "2026-03-01T10:00:00.000Z",
            })
    ids = _by_id(build_sensor_list(by_key))
    assert ids["powersensor_current_phase_a"]["value"] == "2.0"
    assert ids["powersensor_current_phase_c"]["value"] == "0.0"


def test_calculated_currents_skip_unavailable_inputs():
    by_key = {
        "Power.AC.Phase.A": [{"name": "PowerSensor: Power AC Phase (A)", "group": "PowerSensor",
                              "value": None, "available": False}],
        "Voltage.Phase.A": [{"name": "PowerSensor: Voltage Phase (A)", "group": "PowerSensor",
                             "value": 230, "available": True}],
    }
    ids = _by_id(build_sensor_list(by_key))
    assert "powersensor_current_phase_a" not in ids


def test_duplicate_ids_keep_first():
    first = [{"name": "Inverter: Power DC Total", "group": "Inverter", "value": 1}]
    second = [{"name": "Inverter: Power DC Total", "group": "Inverter", "value": 2}]
    sensors = build_sensor_list({"a": first, "b": second})
    assert [s["value"] for s in sensors] == [1]


@pytest.mark.parametrize("raw, expected", [
    ("1.10", "1.10"),
    ("0123", "0123"),
    ("2.3.1", "2.3.1"),
    (3, 3),
    (1.10, 1.1),
])
def test_strings_stay_strings_numbers_stay_numbers(raw, expected):
    sensor = _one({"status": "available", "key": "Version.SW.Wallbox", "value": raw,
                   "deviceType": "wallbox", "timestamp": "2026-03-01T10:00:00.000Z"})
    assert sensor["value"] == expected
    assert type(sensor["value"]) is type(expected)


def test_websocket_table_keeps_the_old_groups():
    """On 8.51/8.52 the WebSocket rows carry no card and take their group from
    SENSOR_KEY_GROUPS; only Enpal API and InfluxDB use the 8.53 groups."""
    for key in ("Energy.Battery.Charge.Lifetime", "Energy.Battery.Discharge.Lifetime"):
        assert SENSOR_KEY_GROUPS[key] == "Inverter"
        assert OFFICIAL_KEY_GROUPS[key] == "Battery"
    assert SENSOR_KEY_GROUPS["Eebus.Ski"] == "ControlBox"
    assert OFFICIAL_KEY_GROUPS["Eebus.Ski"] == "IoTEdgeDevice"


def test_battery_serial_number_keys_share_one_entity():
    """F6: Battery.SerialNumber (API only) and SerialNumber.Battery (page)
    carry the same value; both map to serialnumber_battery."""
    from custom_components.enpal_webparser.api.enpal_api_mapping import build_sensor_list

    by_key = {}
    for key in ("SerialNumber.Battery", "Battery.SerialNumber"):
        by_key[key] = api_value_to_sensors({"status": "available", "key": key,
                                            "deviceType": "battery", "value": "BT0001",
                                            "timestamp": "2026-12-14T10:00:00Z"})
    ids = [make_id(s["name"]) for s in build_sensor_list(by_key)]
    assert ids.count("serialnumber_battery") == 1
    assert "battery_serialnumber" not in ids
    # The page key missing: the API key keeps the entity alive.
    by_key["SerialNumber.Battery"] = api_value_to_sensors(
        {"status": "missing", "key": "SerialNumber.Battery", "deviceType": "battery"},
        by_key["SerialNumber.Battery"])
    kept = [s for s in build_sensor_list(by_key) if make_id(s["name"]) == "serialnumber_battery"]
    assert kept[0]["value"] == "BT0001"
