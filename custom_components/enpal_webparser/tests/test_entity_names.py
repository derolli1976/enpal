#
# Tests for Enpal Webparser - entity names and entity ids
#
# Since 4.0.0 the entities use Home Assistant's standard names
# (has_entity_name, translated names for the fixed entities). They still
# suggest the entity ids from before, so new installations get the same ids
# as existing ones and the ids in the README stay valid.
#
# To run: pytest custom_components/enpal_webparser/tests/test_entity_names.py
#

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.util import slugify

from custom_components.enpal_webparser import button as button_platform
from custom_components.enpal_webparser import select as select_platform
from custom_components.enpal_webparser import switch as switch_platform
from custom_components.enpal_webparser.api.enpal_api_mapping import (
    api_value_to_sensors,
    build_sensor_list,
)
from custom_components.enpal_webparser.api.influx_client import (
    EnpalInfluxClient,
    parse_influx_csv,
)
from custom_components.enpal_webparser.devices import SUB_DEVICE_GROUPS
from custom_components.enpal_webparser.entity_factory import (
    _display_name,
    build_sensor_entity,
)
from custom_components.enpal_webparser.sensor import (
    CumulativeEnergySensor,
    DailyResetFromEntitySensor,
    WallboxModeSensor,
    WallboxNativeModeSensor,
    WallboxNativeStatusSensor,
    WallboxStatusSensor,
)
from custom_components.enpal_webparser.utils import parse_enpal_html_sensors

TESTS = Path(__file__).parent
FIXTURES = TESTS / "fixtures"
COMPONENT = TESTS.parent
README = COMPONENT.parent.parent / "README.md"

# Fixed entities: entity id from before 4.0.0 -> (platform, translation key).
FIXED_ENTITIES = {
    "button.wallbox_ladevorgang_starten": ("button", "start_charging"),
    "button.wallbox_ladevorgang_stoppen": ("button", "stop_charging"),
    "button.wallbox_modus_eco_aktivieren": ("button", "set_mode_eco"),
    "button.wallbox_modus_full_aktivieren": ("button", "set_mode_full"),
    "button.wallbox_modus_solar_aktivieren": ("button", "set_mode_solar"),
    "button.wallbox_modus_smart_aktivieren": ("button", "set_mode_smart"),
    "switch.wallbox_charging": ("switch", "charging"),
    "select.wallbox_mode": ("select", "mode"),
    "sensor.inverter_energy_produced_total_dc": ("sensor", "dc_energy_total"),
    "sensor.inverter_energy_produced_today_dc": ("sensor", "dc_energy_today"),
    "sensor.wallbox_lademodus": ("sensor", "charging_mode"),
    "sensor.wallbox_status": ("sensor", "status"),
}


def _translations(lang: str) -> dict:
    path = COMPONENT / "translations" / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _fixture_sensors() -> list[dict]:
    """Sensor dicts of all data sources, from the test fixtures."""
    sensors = []
    for html in sorted(FIXTURES.glob("*.html")):
        sensors += parse_enpal_html_sensors(html.read_text(encoding="utf-8"))
    client = EnpalInfluxClient("http://192.168.1.50", token="t", org="enpal")
    csv = (FIXTURES / "influx_last_values.csv").read_text(encoding="utf-8")
    sensors += client.sensors_from_rows(parse_influx_csv(csv))
    for doc_path in sorted((FIXTURES / "enpal_api").glob("*.json")):
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        by_key = {}
        for value in doc.get("values", []):
            found = api_value_to_sensors(value, by_key.get(value.get("key")))
            if found:
                by_key[value["key"]] = found
        sensors += build_sensor_list(by_key)
    return sensors


FIXTURE_SENSORS = _fixture_sensors()


def _entity(sensor: dict):
    return build_sensor_entity(sensor, SimpleNamespace(data=[sensor]))


async def _fixed_entities() -> list:
    hass = Mock()
    hass.data = {}
    entry = SimpleNamespace(
        options={},
        runtime_data=SimpleNamespace(wallbox_client=Mock(), wallbox_ready=True),
    )
    buttons = []
    await button_platform.async_setup_entry(hass, entry, buttons.extend)
    total = CumulativeEnergySensor(hass, Mock(data=[]), [], 60)
    return [
        *buttons,
        switch_platform.EnpalWallboxSwitch(hass, Mock(), 60),
        select_platform.EnpalWallboxModeSelect(hass, Mock()),
        total,
        DailyResetFromEntitySensor(hass, total),
        WallboxModeSensor(SimpleNamespace(data={})),
        WallboxStatusSensor(SimpleNamespace(data={})),
        WallboxNativeModeSensor(SimpleNamespace(data=[]), "wallbox_mode_charge_connector_1"),
        WallboxNativeStatusSensor(SimpleNamespace(data=[]), "status_wallbox_connector_1"),
    ]


def test_fixture_sensors_keep_their_entity_ids():
    """Every sensor suggests the id its name gave it before 4.0.0."""
    assert len(FIXTURE_SENSORS) > 500
    for sensor in FIXTURE_SENSORS:
        group = sensor.get("group", "")
        old_name = _display_name(sensor["name"], group) if group else sensor["name"]
        entity = _entity(sensor)
        assert entity.has_entity_name
        assert entity.entity_id == f"sensor.{slugify(old_name)}", sensor["name"]


def test_sub_device_sensors_leave_the_device_out_of_the_name():
    """Home Assistant puts the device name in front; it must not appear twice."""
    for sensor in FIXTURE_SENSORS:
        group = sensor.get("group", "")
        if group in SUB_DEVICE_GROUPS:
            name = _entity(sensor).name
            assert not name.lower().startswith(f"{group.lower()}:"), name


@pytest.mark.parametrize("raw, group, name, entity_id", [
    ("Inverter: Power DC Total", "Inverter",
     "Power DC Total", "sensor.inverter_power_dc_total"),
    ("Heatpump Energy Consumption Total Lifetime", "Heatpump",
     "Energy Consumption Total Lifetime", "sensor.heatpump_energy_consumption_total_lifetime"),
    ("Current Wallbox Connector 1 Phase (B)", "Wallbox",
     "Current Connector 1 Phase (B)", "sensor.wallbox_current_connector_1_phase_b"),
    ("PowerSensor: Voltage Phase (A)", "PowerSensor",
     "Voltage Phase (A)", "sensor.powersensor_voltage_phase_a"),
    # Groups on the Enpal Box itself keep their prefix.
    ("Site Data: Energy Consumption Total Day", "Site Data",
     "Site Data: Energy Consumption Total Day", "sensor.site_data_energy_consumption_total_day"),
    ("IoTEdgeDevice: LTE RSSI", "IoTEdgeDevice",
     "IoTEdgeDevice: LTE RSSI", "sensor.iotedgedevice_lte_rssi"),
    ("Test Sensor", "", "Test Sensor", "sensor.test_sensor"),
])
def test_sensor_name_and_entity_id(raw, group, name, entity_id):
    entity = _entity({"name": raw, "group": group, "value": 1})
    assert entity.name == name
    assert entity.entity_id == entity_id


@pytest.mark.asyncio
async def test_readme_entity_ids_exist():
    """The entity ids the README names (Energy dashboard) are the real ones."""
    documented = set(re.findall(
        r"`((?:sensor|switch|select|button)\.[a-z0-9_]+)`",
        README.read_text(encoding="utf-8"),
    ))
    assert documented
    produced = {_entity(sensor).entity_id for sensor in FIXTURE_SENSORS}
    produced |= {entity.entity_id for entity in await _fixed_entities()}
    assert documented <= produced, sorted(documented - produced)


@pytest.mark.asyncio
async def test_fixed_entities_use_translated_names_and_keep_their_ids():
    entities = await _fixed_entities()
    assert {entity.entity_id for entity in entities} == set(FIXED_ENTITIES)
    translations = {lang: _translations(lang)["entity"] for lang in ("en", "de")}
    for entity in entities:
        platform, key = FIXED_ENTITIES[entity.entity_id]
        assert entity.has_entity_name
        assert entity.translation_key == key
        # No fixed name: Home Assistant takes the translated one.
        assert not hasattr(entity, "_attr_name"), entity.entity_id
        for lang, entity_translations in translations.items():
            assert entity_translations[platform][key]["name"], (lang, platform, key)


@pytest.mark.parametrize("lang", ["en", "de"])
def test_no_two_fixed_entities_share_a_name_on_one_device(lang):
    """Mode select and mode sensor are both on the wallbox device."""
    entity_translations = _translations(lang)["entity"]
    names = [
        entity_translations[platform][key]["name"]
        for platform, key in set(FIXED_ENTITIES.values())
    ]
    assert len(names) == len(set(names))


def test_entity_translations_match_in_both_languages():
    en, de = (_translations(lang)["entity"] for lang in ("en", "de"))
    assert {platform: sorted(keys) for platform, keys in en.items()} == {
        platform: sorted(keys) for platform, keys in de.items()
    }
    for platform, keys in en.items():
        for key in keys:
            assert re.fullmatch(r"[a-z0-9_]+", key), (platform, key)
