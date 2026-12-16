#
# Tests for Enpal Webparser - counter_guard.py and its use in energy sensors
#
# To run: pytest custom_components/enpal_webparser/tests/test_counter_guard.py
#

from unittest.mock import Mock

from custom_components.enpal_webparser import entity_factory
from custom_components.enpal_webparser.counter_guard import (
    CONFIRM_SECONDS,
    CounterJumpGuard,
)
from custom_components.enpal_webparser.entity_factory import build_sensor_entity


def _feed(guard, readings):
    """Feed (seconds, value) pairs; return the visible value after each."""
    return [value if guard.update(value, t) else guard.accepted for t, value in readings]


def test_register_mixup_from_live_box_is_held_back():
    # 10.12.2026 17:45: the daily production counter showed the lifetime
    # export reading for one read cycle (~15 s).
    guard = CounterJumpGuard("kWh")
    shown = _feed(guard, [(0, 1.39), (5, 1.39), (10, 22264.76), (15, 22264.76),
                          (25, 22264.76), (30, 1.39), (35, 1.4)])
    assert shown == [1.39, 1.39, 1.39, 1.39, 1.39, 1.39, 1.4]
    assert not guard.holding


def test_normal_growth_passes():
    guard = CounterJumpGuard("kWh")
    # 10 kW for an hour, read every 5 s
    for i in range(721):
        assert guard.update(1000 + 10 * i * 5 / 3600, i * 5)


def test_growth_after_a_long_gap_passes():
    guard = CounterJumpGuard("kWh")
    assert guard.update(1000.0, 0)
    assert guard.update(1030.0, 3600)  # 30 kWh in an hour without readings


def test_small_dips_pass():
    guard = CounterJumpGuard("kWh")
    assert guard.update(38612.66, 0)
    assert guard.update(38612.63, 5)


def test_midnight_reset_is_accepted_after_confirmation():
    guard = CounterJumpGuard("kWh")
    guard.update(50.16, 0)
    t, value = 5, 0.0
    assert not guard.update(value, t)
    accepted = False
    while t < 5 + CONFIRM_SECONDS:
        t += 5
        value += 0.01
        accepted = guard.update(value, t)
    assert accepted and guard.accepted == value and not guard.holding


def test_dip_to_zero_and_back_is_held_back():
    guard = CounterJumpGuard("kWh")
    guard.update(38612.0, 0)
    assert not guard.update(0, 5)
    assert guard.update(38612.01, 10)
    assert guard.accepted == 38612.01


def test_wh_counters_use_their_unit():
    guard = CounterJumpGuard("Wh")
    assert guard.update(1_000_000, 0)
    assert guard.update(1_000_050, 5)          # 50 Wh in 5 s: plausible
    assert not guard.update(2_000_000, 10)     # 1 MWh in 5 s: not


def test_strings_and_non_numeric_values():
    guard = CounterJumpGuard("kWh")
    assert guard.update("12.3", 0)
    assert guard.update("n/a", 5)               # never interferes
    assert not guard.update("99999", 10)
    assert guard.accepted == "12.3"


def test_unknown_unit_is_not_guarded():
    guard = CounterJumpGuard("kVAh")
    assert guard.update(1, 0) and guard.update(10**6, 1)


# --- energy sensor entity ---------------------------------------------------

def _energy_sensor(monkeypatch, name="Inverter: Energy Production Total Day", **extra):
    clock = {"t": 0.0}
    monkeypatch.setattr(entity_factory.time, "monotonic", lambda: clock["t"])
    coordinator = Mock()
    sensor_dict = {"name": name, "value": 1.39, "unit": "kWh", "device_class": "energy",
                   "enabled": True, **extra}
    coordinator.data = [sensor_dict]
    entity = build_sensor_entity(sensor_dict, coordinator)
    entity.async_write_ha_state = Mock()

    def push(value, t):
        clock["t"] = t
        coordinator.data = [{**sensor_dict, "value": value}]
        entity._handle_coordinator_update()  # noqa: SLF001
        return entity.native_value

    push(1.39, 0)
    return entity, push


def test_energy_sensor_holds_back_jump(monkeypatch, caplog):
    entity, push = _energy_sensor(monkeypatch)
    assert push(22264.76, 10) == 1.39
    assert entity.extra_state_attributes["enpal_held_back_value"] == 22264.76
    assert push(22264.76, 15) == 1.39
    assert sum("implausible jump" in r.message for r in caplog.records) == 1
    assert push(1.39, 30) == 1.39
    assert "enpal_held_back_value" not in entity.extra_state_attributes
    assert push(1.45, 35) == 1.45


def test_battery_level_is_not_guarded(monkeypatch):
    # Stored energy (state class measurement) may fall quickly.
    entity, push = _energy_sensor(monkeypatch, name="Energy Battery Charge Level",
                                  group="Battery")
    assert entity.state_class == "measurement"
    assert push(0.2, 5) == 0.2


def test_stale_reading_does_not_confirm_a_held_back_jump(monkeypatch):
    """Repeated last known values must not count as a persisting reading."""
    entity, push = _energy_sensor(monkeypatch)
    assert push(22264.76, 10) == 1.39

    def push_stale(t):
        monkeypatch.setattr(entity_factory.time, "monotonic", lambda: t)
        entity.coordinator.data = [{**entity.coordinator.data[0], "stale": True}]
        entity._handle_coordinator_update()  # noqa: SLF001
        return entity.native_value

    # Failed updates repeat the rejected value far beyond CONFIRM_SECONDS.
    assert push_stale(200) == 1.39
    assert push_stale(400) == 1.39
    assert entity.extra_state_attributes["enpal_held_back_value"] == 22264.76


def test_unavailable_reading_does_not_feed_the_guard(monkeypatch):
    entity, push = _energy_sensor(monkeypatch, available=False)
    assert entity._guard.accepted is None  # noqa: SLF001
