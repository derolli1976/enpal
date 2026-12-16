"""The wallbox is set up when the box reports one (no option since 4.0.0)."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.enpal_webparser import wallbox_api
from custom_components.enpal_webparser.wallbox_api import async_on_wallbox, wallbox_present


@pytest.mark.parametrize("data, present", [
    ([], False),
    ([{"name": "Inverter: Power DC Total", "group": "Inverter", "value": 5}], False),
    ([{"name": "Status Wallbox Connector 1", "group": "Wallbox", "value": None}], False),
    ([{"name": "Status Wallbox Connector 1", "group": "Wallbox", "value": "",
       "available": True}], False),
    ([{"name": "Status Wallbox Connector 1", "group": "Wallbox", "value": "Available",
       "available": False}], False),
    ([{"name": "Status Wallbox Connector 1", "group": "Wallbox", "value": "Available"}], True),
    ([{"name": "Power Wallbox Connector 1 Charging", "group": "Wallbox", "value": 0}], True),
])
def test_wallbox_present(data, present):
    assert wallbox_present(data) is present


class _Signals:
    def __init__(self):
        self.targets = {}

    def connect(self, hass, signal, target):
        self.targets.setdefault(signal, []).append(target)
        return Mock()

    def send(self, signal):
        for target in self.targets.get(signal, []):
            target()


def _entry(client=True, ready=False):
    return SimpleNamespace(
        entry_id="e1",
        runtime_data=SimpleNamespace(wallbox_client=Mock() if client else None,
                                     wallbox_ready=ready),
        async_on_unload=Mock(),
    )


@pytest.fixture
def signals(monkeypatch):
    signals = _Signals()
    monkeypatch.setattr(wallbox_api, "async_dispatcher_connect", signals.connect)
    return signals


def test_controls_wait_for_the_wallbox(signals):
    added = []
    async_on_wallbox(Mock(), _entry(), lambda: added.append(1))
    assert added == []
    signals.send(wallbox_api.wallbox_signal("e1"))
    signals.send(wallbox_api.wallbox_signal("e1"))
    assert added == [1]  # once


def test_controls_at_once_when_the_wallbox_is_known(signals):
    added = []
    async_on_wallbox(Mock(), _entry(ready=True), lambda: added.append(1))
    assert added == [1]
    assert signals.targets == {}


def test_no_controls_without_a_way_to_control(signals):
    """Firmware before 8.50 without the Enpal API: no /wallbox page."""
    added = []
    async_on_wallbox(Mock(), _entry(client=False, ready=True), lambda: added.append(1))
    signals.send(wallbox_api.wallbox_signal("e1"))
    assert added == []
