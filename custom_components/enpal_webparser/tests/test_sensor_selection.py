"""
Unit tests for CumulativeEnergySensor DC power sensor selection logic.

Tests the three-tier fallback system:
1. Explicit candidate list (known sensors)
2. Pattern matching (inverter_power_dc_total*)
3. Fallback with logging
"""

import pytest
from unittest.mock import Mock, patch, MagicMock
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.enpal_webparser.sensor import CumulativeEnergySensor
from custom_components.enpal_webparser.utils import make_id


@pytest.fixture
def mock_hass():
    """Create a mock Home Assistant instance."""
    hass = Mock(spec=HomeAssistant)
    hass.data = {"enpal_webparser": {}}
    return hass


@pytest.fixture
def mock_coordinator(mock_hass):
    """Create a mock DataUpdateCoordinator."""
    coordinator = Mock(spec=DataUpdateCoordinator)
    coordinator.data = []
    # Instance attribute of the real coordinator, unknown to the spec.
    coordinator.last_update_success = True
    coordinator.async_add_listener = Mock()
    return coordinator


def create_sensor_with_mocked_state(mock_hass, mock_coordinator, sensor_names, interval=60):
    """Helper to create a sensor with async_write_ha_state mocked."""
    sensor = CumulativeEnergySensor(mock_hass, mock_coordinator, sensor_names, interval)
    sensor.async_write_ha_state = Mock()
    return sensor


class TestCumulativeEnergySensorSelection:
    """Test sensor selection logic for different inverter types."""
    
    def test_huawei_sensor_selection(self, mock_hass, mock_coordinator):
        """Test that Huawei sensor is selected when available (Priority 1)."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"]
        )
        
        # Trigger update to determine active source
        sensor._handle_coordinator_update()
        
        # Should select Huawei sensor
        assert sensor._active_source_uid == make_id("Inverter: Power DC Total (Huawei)")
        assert sensor._active_source_uid == "inverter_power_dc_total_huawei"
    
    def test_calculated_sensor_as_last_resort(self, mock_hass, mock_coordinator):
        """Test that calculated sensor is ONLY used as absolute last resort (Priority 4).
        
        Calculated sensor should only be used when no other options exist.
        """
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total Calculated", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total Calculated"]
        )
        sensor._handle_coordinator_update()
        
        # Should select calculated sensor (only available DC power sensor)
        assert sensor._active_source_uid == "inverter_power_dc_total_calculated"
    
    def test_generic_sensor_selection(self, mock_hass, mock_coordinator):
        """Test that generic sensor is selected when Huawei not available (Priority 2)."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor_names = [
            "Inverter: Power DC Total (Huawei)",
            "Inverter: Power DC Total",
            "Inverter: Power DC Total Calculated",
        ]
        sensor = create_sensor_with_mocked_state(mock_hass, mock_coordinator, sensor_names)
        sensor._handle_coordinator_update()
        
        # Should select generic sensor (higher priority than calculated)
        assert sensor._active_source_uid == "inverter_power_dc_total"
    
    def test_pattern_matching_unknown_sensor(self, mock_hass, mock_coordinator):
        """Test that manufacturer-specific sensors are found (Priority 2).
        
        Tests the cascade: Huawei → Manufacturer-specific (SMA, Fronius) → Generic → Calculated
        This verifies manufacturer-specific sensors are detected and prioritized.
        """
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (SMA)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        # Simulate the setup code finding the sensor and passing it to the sensor class
        sensor = create_sensor_with_mocked_state(
            mock_hass, 
            mock_coordinator, 
            ["Inverter: Power DC Total (SMA)"]  # Manufacturer-specific result from setup
        )
        sensor._handle_coordinator_update()
        
        # Should use the manufacturer-specific sensor
        assert sensor._active_source_uid == "inverter_power_dc_total_sma"
    
    def test_no_matching_sensor_fallback(self, mock_hass, mock_coordinator):
        """Test fallback behavior when no suitable sensor found."""
        mock_coordinator.data = [
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Battery: Power", "value": "1000", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor_names = [
            "Inverter: Power DC Total (Huawei)",
            "Inverter: Power DC Total",
            "Inverter: Power DC Total Calculated",
        ]
        
        with patch('custom_components.enpal_webparser.sensor._LOGGER') as mock_logger:
            sensor = create_sensor_with_mocked_state(mock_hass, mock_coordinator, sensor_names)
            sensor._handle_coordinator_update()
            
            # Should remain None (no sensor found)
            assert sensor._active_source_uid is None
            
            # Should have logged warning
            mock_logger.warning.assert_called_once()
            warning_msg = mock_logger.warning.call_args[0][0]
            assert "No suitable DC power sensor found" in warning_msg
    
    def test_energy_calculation_with_selected_sensor(self, mock_hass, mock_coordinator):
        """Test that energy calculation works with auto-selected sensor.
        
        Uses controlled timestamps to verify the integration:
        - First update at t=0: uses fallback interval (3600s = 1h)
        - Second update at t=3600s: uses real elapsed time (1h)
        """
        from datetime import datetime, timedelta

        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], 3600
        )
        sensor._value = 0.0
        
        # First update at t=0 — no previous timestamp, uses fallback interval (1h)
        t0 = datetime(2024, 1, 1, 12, 0, 0)
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = t0
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            sensor._handle_coordinator_update()
        
        # Should have calculated energy: 5000W * 1h / 1000 = 5 kWh
        assert sensor._active_source_uid == "inverter_power_dc_total_huawei"
        assert sensor._value == pytest.approx(5.0, rel=0.01)
        
        # Second update 1 hour later with different power
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "3000", "timestamp": "01/01/2024 13:00:00"},
        ]
        t1 = t0 + timedelta(hours=1)
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = t1
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            sensor._handle_coordinator_update()
        
        # Should add: 5 + 3 = 8 kWh
        assert sensor._value == pytest.approx(8.0, rel=0.01)
    
    def test_pattern_does_not_match_wrong_sensors(self, mock_hass, mock_coordinator):
        """Test that pattern matching is specific and doesn't match wrong sensors."""
        mock_coordinator.data = [
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Battery: Power DC", "value": "1000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power Reactive", "value": "100", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor_names = [
            "Inverter: Power DC Total (Huawei)",
            "Inverter: Power DC Total",
            "Inverter: Power DC Total Calculated",
        ]
        
        with patch('custom_components.enpal_webparser.sensor._LOGGER') as mock_logger:
            sensor = create_sensor_with_mocked_state(mock_hass, mock_coordinator, sensor_names)
            sensor._handle_coordinator_update()
            
            # Should NOT match any of these wrong sensors
            assert sensor._active_source_uid is None
            mock_logger.warning.assert_called_once()

    def test_source_found_on_later_update(self, mock_hass, mock_coordinator):
        """Sensors arriving after setup are picked up on a later update.

        On firmware 8.51 the first fetch only carries the Site Data card; the
        inverter sensors arrive a few seconds later via WebSocket push
        (issue #177). The warning must be logged only once, not per update.
        """
        mock_coordinator.data = [
            {"name": "Site Data: Power Consumption Total", "value": "9000", "timestamp": "01/01/2024 12:00:00"},
        ]

        with patch('custom_components.enpal_webparser.sensor._LOGGER') as mock_logger:
            sensor = create_sensor_with_mocked_state(
                mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"]
            )
            sensor._value = 0.0
            sensor._handle_coordinator_update()
            sensor._handle_coordinator_update()
            sensor._handle_coordinator_update()

            # No source yet, warning logged exactly once despite three updates
            assert sensor._active_source_uid is None
            mock_logger.warning.assert_called_once()

            # FoxESS box: the generic DC sensor appears via WebSocket push
            mock_coordinator.data = [
                {"name": "Site Data: Power Consumption Total", "value": "9000", "timestamp": "01/01/2024 12:00:00"},
                {"name": "Inverter: Power DC Total", "value": "5000", "timestamp": "01/01/2024 12:00:05"},
            ]
            sensor._handle_coordinator_update()

            assert sensor._active_source_uid == "inverter_power_dc_total"
            mock_logger.warning.assert_called_once()

    def test_manufacturer_specific_beats_generic(self, mock_hass, mock_coordinator):
        """Manufacturer-specific sensors win over generic even without being a candidate."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power DC Total (SMA)", "value": "5100", "timestamp": "01/01/2024 12:00:00"},
        ]

        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"]
        )
        sensor._handle_coordinator_update()

        assert sensor._active_source_uid == "inverter_power_dc_total_sma"

    
    def test_multiple_matching_sensors_first_wins(self, mock_hass, mock_coordinator):
        """Test that first matching sensor in priority order is selected.
        
        Priority order: 
        1. Huawei (highest) 
        2. Generic 
        3. Calculated (lowest - least accurate)
        """
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power DC Total (Huawei)", "value": "5100", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power DC Total Calculated", "value": "4900", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor_names = [
            "Inverter: Power DC Total (Huawei)",
            "Inverter: Power DC Total",
            "Inverter: Power DC Total Calculated",
        ]
        sensor = create_sensor_with_mocked_state(mock_hass, mock_coordinator, sensor_names)
        sensor._handle_coordinator_update()
        
        # Should select Huawei (highest priority)
        assert sensor._active_source_uid == "inverter_power_dc_total_huawei"
    
    def test_generic_preferred_over_calculated(self, mock_hass, mock_coordinator):
        """Test that generic sensor is preferred over calculated (Priority 3 vs 4).
        
        When both generic and calculated are available, generic should win.
        """
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power DC Total Calculated", "value": "4900", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total"]
        )
        sensor._handle_coordinator_update()
        
        # Should select generic over calculated (higher priority, direct measurement)
        assert sensor._active_source_uid == "inverter_power_dc_total"
    
    def test_manufacturer_specific_preferred_over_generic(self, mock_hass, mock_coordinator):
        """Test that manufacturer-specific sensor is preferred over generic (Priority 2 vs 3).
        
        When both manufacturer-specific (e.g., Fronius) and generic are available,
        manufacturer-specific should win.
        """
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Fronius)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power DC Total", "value": "4900", "timestamp": "01/01/2024 12:00:00"},
            {"name": "Inverter: Power AC", "value": "4800", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Fronius)"]
        )
        sensor._handle_coordinator_update()
        
        # Should select manufacturer-specific over generic
        assert sensor._active_source_uid == "inverter_power_dc_total_fronius"
    
    def test_sensor_selection_persistence(self, mock_hass, mock_coordinator):
        """Test that sensor selection persists across updates."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"]
        )
        sensor._value = 0.0
        
        # First update
        sensor._handle_coordinator_update()
        selected_sensor = sensor._active_source_uid
        
        # Second update - should use same sensor
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "6000", "timestamp": "01/01/2024 12:01:00"},
        ]
        sensor._handle_coordinator_update()
        
        # Should still use same sensor (not re-detect)
        assert sensor._active_source_uid == selected_sensor
    
    def test_extra_state_attributes_shows_source(self, mock_hass, mock_coordinator):
        """Test that extra_state_attributes shows which sensor is used."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total Calculated", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total Calculated"]
        )
        
        # Before update - not determined
        attrs = sensor.extra_state_attributes
        assert attrs["source_sensor"] == "Not determined"
        
        # After update - shows selected sensor
        sensor._handle_coordinator_update()
        attrs = sensor.extra_state_attributes
        assert attrs["source_sensor"] == "inverter_power_dc_total_calculated"
    
    def test_make_id_consistency(self, mock_hass, mock_coordinator):
        """Test that make_id transformation is consistent."""
        from custom_components.enpal_webparser.utils import make_id
        
        # Test various sensor names
        assert make_id("Inverter: Power DC Total (Huawei)") == "inverter_power_dc_total_huawei"
        assert make_id("Inverter: Power DC Total Calculated") == "inverter_power_dc_total_calculated"
        assert make_id("Inverter: Power DC Total") == "inverter_power_dc_total"
        assert make_id("Inverter: Power DC Total SMA") == "inverter_power_dc_total_sma"


class TestCumulativeEnergySensorElapsedTime:
    """Test that the energy calculation uses real elapsed time, not the configured interval.

    In WebSocket mode, updates arrive more frequently (e.g. every 15s) than the
    configured polling interval (e.g. 60s).  Using the configured interval would
    over-count energy by a factor of (interval / real_elapsed).
    """

    def test_first_update_uses_fallback_interval(self, mock_hass, mock_coordinator):
        """On the very first update, use the configured interval as fallback."""
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "6000", "timestamp": "01/01/2024 12:00:00"},
        ]
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], interval=60
        )
        sensor._value = 0.0

        sensor._handle_coordinator_update()

        # 6000 W * (60s / 3600) / 1000 = 0.1 kWh
        assert sensor._value == pytest.approx(0.1, abs=1e-6)

    def test_elapsed_time_used_for_subsequent_updates(self, mock_hass, mock_coordinator):
        """After the first update, real elapsed time must be used."""
        from datetime import datetime, timedelta

        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "6000", "timestamp": "01/01/2024 12:00:00"},
        ]
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], interval=60
        )
        sensor._value = 0.0

        # Simulate first update at a known time
        t0 = datetime(2024, 6, 1, 12, 0, 0)
        sensor._last_update_time = t0
        sensor._active_source_uid = "inverter_power_dc_total_huawei"

        # Simulate second update 15 seconds later (WebSocket push)
        t1 = t0 + timedelta(seconds=15)
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = t1
            mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
            sensor._handle_coordinator_update()

        # 6000 W * (15s / 3600) / 1000 = 0.025 kWh
        assert sensor._value == pytest.approx(0.025, abs=1e-6)

    def test_rapid_updates_do_not_overcount(self, mock_hass, mock_coordinator):
        """Simulate 4 rapid updates at 15s intervals — total must match 1 minute of production."""
        from datetime import datetime, timedelta

        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "3600", "timestamp": "01/01/2024 12:00:00"},
        ]
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], interval=60
        )
        sensor._value = 0.0
        sensor._active_source_uid = "inverter_power_dc_total_huawei"

        base_time = datetime(2024, 6, 1, 12, 0, 0)
        sensor._last_update_time = base_time

        # 4 updates, each 15 seconds apart — totalling 60 seconds
        for i in range(1, 5):
            t = base_time + timedelta(seconds=15 * i)
            with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
                mock_dt.now.return_value = t
                mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
                sensor._handle_coordinator_update()

        # 3600 W * (60s total / 3600) / 1000 = 0.06 kWh
        # This is the same result as a single 60s poll — no overcounting.
        assert sensor._value == pytest.approx(0.06, abs=1e-6)

    def test_old_interval_would_overcount(self, mock_hass, mock_coordinator):
        """Demonstrate that using the fixed interval in the same scenario would overcount.

        With 4 updates at 15s intervals but interval=60s the old code would have
        calculated 4 * (3600 * 60/3600 / 1000) = 4 * 0.06 = 0.24 kWh instead of
        the correct 0.06 kWh — a 4× overcounting.

        This test verifies the fix by asserting the correct value (0.06 kWh).
        """
        from datetime import datetime, timedelta

        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "3600", "timestamp": "01/01/2024 12:00:00"},
        ]
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], interval=60
        )
        sensor._value = 0.0
        sensor._active_source_uid = "inverter_power_dc_total_huawei"

        base_time = datetime(2024, 6, 1, 12, 0, 0)
        sensor._last_update_time = base_time

        for i in range(1, 5):
            t = base_time + timedelta(seconds=15 * i)
            with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
                mock_dt.now.return_value = t
                mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
                sensor._handle_coordinator_update()

        # Must NOT be 0.24 (the old bug) — must be 0.06
        assert sensor._value != pytest.approx(0.24, abs=0.01)
        assert sensor._value == pytest.approx(0.06, abs=1e-6)
        
        # Verify sensor uses same transformation
        mock_coordinator.data = [
            {"name": "Inverter: Power DC Total (Huawei)", "value": "5000", "timestamp": "01/01/2024 12:00:00"},
        ]
        
        sensor = create_sensor_with_mocked_state(
            mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"]
        )
        sensor._handle_coordinator_update()
        
        # Should match make_id output
        assert sensor._active_source_uid == make_id("Inverter: Power DC Total (Huawei)")


def test_unavailable_reading_accrues_nothing_and_resets_time_base(mock_hass, mock_coordinator):
    """Enpal API mode: a missing DC reading must not create a phantom spike."""
    from datetime import datetime, timedelta

    sensor = create_sensor_with_mocked_state(
        mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], 60
    )
    sensor._value = 0.0
    name = "Inverter: Power DC Total (Huawei)"
    t0 = datetime(2026, 3, 1, 12, 0, 0)

    def _update(at, value, available=True):
        mock_coordinator.data = [{"name": name, "value": value, "available": available}]
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = at
            sensor._handle_coordinator_update()

    _update(t0, 6000)  # fallback interval 60 s -> 0.1 kWh
    assert sensor._value == pytest.approx(0.1)

    with patch("custom_components.enpal_webparser.sensor._LOGGER") as mock_logger:
        _update(t0 + timedelta(minutes=1), None, available=False)
        mock_logger.warning.assert_not_called()
    assert sensor._value == pytest.approx(0.1)
    assert sensor._last_update_time is None

    # Back after a 3 hour gap: only the fallback interval is accrued, not 3 h.
    _update(t0 + timedelta(hours=3), 6000)
    assert sensor._value == pytest.approx(0.2)


def test_stale_reading_accrues_nothing_and_keeps_time_base(mock_hass, mock_coordinator):
    """Last known values repeated after a failed update are no new reading."""
    from datetime import datetime, timedelta

    sensor = create_sensor_with_mocked_state(
        mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], 60
    )
    sensor._value = 0.0
    name = "Inverter: Power DC Total (Huawei)"
    t0 = datetime(2026, 3, 1, 12, 0, 0)

    def _update(at, stale=False):
        reading = {"name": name, "value": 6000}
        if stale:
            reading["stale"] = True
        mock_coordinator.data = [reading]
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = at
            sensor._handle_coordinator_update()

    _update(t0)  # fallback interval 60 s -> 0.1 kWh
    assert sensor._value == pytest.approx(0.1)

    # Two failed polls repeat the old reading: nothing is added.
    _update(t0 + timedelta(minutes=1), stale=True)
    _update(t0 + timedelta(minutes=2), stale=True)
    assert sensor._value == pytest.approx(0.1)
    assert sensor._last_update_time == t0

    # The next real reading covers the time since the last one (3 min).
    _update(t0 + timedelta(minutes=3))
    assert sensor._value == pytest.approx(0.1 + 0.3)


def test_failed_update_accrues_nothing_and_resets_time_base(mock_hass, mock_coordinator):
    """Box gone for longer than the grace: the old power is not integrated."""
    from datetime import datetime, timedelta

    sensor = create_sensor_with_mocked_state(
        mock_hass, mock_coordinator, ["Inverter: Power DC Total (Huawei)"], 60
    )
    sensor._value = 0.0
    name = "Inverter: Power DC Total (Huawei)"
    t0 = datetime(2026, 3, 1, 12, 0, 0)
    mock_coordinator.data = [{"name": name, "value": 6000}]

    def _update(at):
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt:
            mock_dt.now.return_value = at
            sensor._handle_coordinator_update()

    _update(t0)
    assert sensor._value == pytest.approx(0.1)

    # The coordinator reports the failure once, still holding the old data.
    mock_coordinator.last_update_success = False
    _update(t0 + timedelta(minutes=4))
    assert sensor._value == pytest.approx(0.1)
    assert sensor._last_update_time is None
    sensor.async_write_ha_state.assert_called()

    # Back after 3 hours: only the fallback interval, not the whole outage.
    mock_coordinator.last_update_success = True
    _update(t0 + timedelta(hours=3))
    assert sensor._value == pytest.approx(0.2)


def test_daily_sensor_follows_the_total_sensor_itself(mock_hass, mock_coordinator):
    """No entity id: renaming the total sensor must not break the daily value."""
    from datetime import datetime, timedelta

    from custom_components.enpal_webparser.sensor import DailyResetFromEntitySensor

    name = "Inverter: Power DC Total (Huawei)"
    total = create_sensor_with_mocked_state(mock_hass, mock_coordinator, [name], 60)
    total._value = 10.0
    daily = DailyResetFromEntitySensor(mock_hass, total)
    daily.async_write_ha_state = Mock()
    unsubscribe = total.add_total_listener(daily._handle_total)
    t0 = datetime(2026, 3, 1, 12, 0, 0)

    def _update(at, watt):
        mock_coordinator.data = [{"name": name, "value": watt}]
        with patch("custom_components.enpal_webparser.sensor.datetime") as mock_dt, \
                patch("custom_components.enpal_webparser.sensor.dt_util.now", return_value=at):
            mock_dt.now.return_value = at
            total._handle_coordinator_update()

    _update(t0, 6000)  # total 10.1 kWh: the day starts here
    assert daily.native_value == 0.0
    _update(t0 + timedelta(minutes=10), 6000)  # +1 kWh
    assert daily.native_value == pytest.approx(1.0)

    _update(t0 + timedelta(days=1), 0)  # first update of the next day
    assert daily.native_value == 0.0

    unsubscribe()  # e.g. the daily entity was removed
    _update(t0 + timedelta(days=1, minutes=10), 6000)
    assert daily.native_value == 0.0


def test_daily_sensor_reports_last_reset_as_local_midnight(mock_hass):
    """State class total needs last_reset as an aware datetime, not an attribute string."""
    from datetime import date

    from homeassistant.util import dt as dt_util

    from custom_components.enpal_webparser.sensor import DailyResetFromEntitySensor

    daily = DailyResetFromEntitySensor(mock_hass, Mock())
    daily._last_reset = date(2026, 12, 14)
    assert daily.last_reset == dt_util.start_of_local_day(date(2026, 12, 14))
    assert daily.last_reset.tzinfo is not None
    assert "last_reset" not in daily.extra_state_attributes
    assert daily.should_poll is False
    # Home Assistant writes the attribute only for state class total, and the
    # restore after a restart reads it back from there.
    written = daily.state_attributes["last_reset"]
    assert written == daily.last_reset.isoformat()
    assert daily._parse_last_reset(written) == date(2026, 12, 14)


@pytest.mark.parametrize("stored, expected", [
    ("2026-12-14", "2026-12-14"),                    # attribute before b10
    ("2026-12-14T00:00:00+01:00", "2026-12-14"),     # last_reset written by HA
    (None, None),
    ("garbage", None),
])
def test_daily_sensor_restores_both_last_reset_formats(stored, expected):
    from datetime import date

    from custom_components.enpal_webparser.sensor import DailyResetFromEntitySensor

    parsed = DailyResetFromEntitySensor._parse_last_reset(stored)
    assert parsed == (date.fromisoformat(expected) if expected else None)
