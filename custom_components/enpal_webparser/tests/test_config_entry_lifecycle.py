"""Regression tests for failed setup, retry, cancellation, and unloading."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed

import custom_components.enpal_webparser as integration
from custom_components.enpal_webparser import coordinator as coordinator_module
from custom_components.enpal_webparser import last_known_data, sensor
from custom_components.enpal_webparser.const import DOMAIN
from custom_components.enpal_webparser.runtime import EnpalRuntimeData


@pytest.fixture
def runtime(monkeypatch):
    """Keep platform registration and client ownership visible to the tests."""
    state = SimpleNamespace(events=[], clients=[], coordinators=[], entities=[])
    state.fail_connect = False
    state.sensors = [{"name": "wallbox_energy", "value": 100.0, "group": "Wallbox"}]
    state.listeners = []
    state.fail_forward = None
    state.entry = SimpleNamespace(
        entry_id="test-entry",
        data={},
        options={
            "url": "http://enpal.test/deviceMessages",
            "data_source": "websocket",
            "interval": 60,
        },
        async_on_unload=Mock(),
        add_update_listener=Mock(return_value=Mock()),
    )
    state.hass = SimpleNamespace(data={}, verify_event_loop_thread=Mock())

    class Client:
        def __init__(self, *args, **kwargs):
            self.connected = False
            self.closed = False
            self.callback = None
            state.clients.append(self)

        async def connect(self):
            state.events.append("connect")
            self.connected = not state.fail_connect
            return self.connected

        def is_connected(self):
            return self.connected

        async def fetch_data(self):
            state.events.append("fetch")
            return {
                "sensors": list(state.sensors),
                "source": "websocket",
            }

        async def close(self):
            state.events.append("close")
            self.closed = True
            self.connected = False

        def set_data_callback(self, callback):
            self.callback = callback

    class Coordinator:
        def __init__(self, hass, logger, *, config_entry, name, update_method,
                     update_interval):
            self.config_entry = config_entry
            self.update_method = update_method
            self.data = None
            self.stopped = False
            state.coordinators.append(self)

        async def async_config_entry_first_refresh(self):
            try:
                self.data = await self.update_method()
            except UpdateFailed as err:
                raise ConfigEntryNotReady(str(err)) from err

        async def async_refresh(self):
            self.data = await self.update_method()

        async def async_shutdown(self):
            state.events.append("shutdown")
            self.stopped = True

        def async_add_listener(self, callback):
            state.listeners.append(callback)
            return Mock()

        def async_update_listeners(self):
            pass

    async def forward(entry, platforms):
        state.events.append("forward")
        if state.fail_forward is not None:
            raise state.fail_forward
        await sensor.async_setup_entry(state.hass, entry, state.entities.extend)

    async def unload(entry, platforms):
        state.events.append("unload")
        return True

    state.hass.config_entries = SimpleNamespace(
        async_forward_entry_setups=AsyncMock(side_effect=forward),
        async_unload_platforms=AsyncMock(side_effect=unload),
        async_update_entry=Mock(),
        async_reload=AsyncMock(),
    )
    state.new_client = Client
    monkeypatch.setattr(integration, "async_setup_devices", Mock(return_value="device"))
    # The Enpal API offer check has its own tests (test_enpal_api_offer.py).
    state.api_check = Mock()
    monkeypatch.setattr(integration, "async_start_enpal_api_check", state.api_check)
    monkeypatch.setattr(integration, "WallboxApiClient", Client)
    monkeypatch.setattr(coordinator_module, "EnpalWebSocketClient", Client)
    # The main coordinator (coordinator.py) and the wallbox status one (sensor.py).
    monkeypatch.setattr(coordinator_module, "DataUpdateCoordinator", Coordinator)
    monkeypatch.setattr(sensor, "DataUpdateCoordinator", Coordinator)
    monkeypatch.setattr(sensor.ir, "async_delete_issue", Mock())
    monkeypatch.setattr(sensor, "_find_wallbox_source", Mock(return_value="wallbox_energy"))
    monkeypatch.setattr(sensor, "_manage_wallbox_status_issue", Mock())
    monkeypatch.setattr(
        sensor, "build_sensor_entity",
        lambda data, coordinator, **kwargs: (data["name"], coordinator),
    )
    for name in (
        "CumulativeEnergySensor", "DailyResetFromEntitySensor",
        "WallboxNativeModeSensor", "WallboxNativeStatusSensor",
    ):
        monkeypatch.setattr(sensor, name, Mock())
    return state


@pytest.mark.asyncio
async def test_connection_failure_does_not_register_platforms(runtime):
    runtime.fail_connect = True
    with pytest.raises(ConfigEntryNotReady):
        await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.api_check.assert_not_called()

    runtime.hass.config_entries.async_forward_entry_setups.assert_not_awaited()
    assert all(client.closed for client in runtime.clients)
    assert all(coordinator.stopped for coordinator in runtime.coordinators)
    assert runtime.entry.runtime_data.coordinator is None
    assert runtime.entry.runtime_data.api_client is None


@pytest.mark.asyncio
async def test_first_fetch_precedes_platform_registration(runtime):
    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.api_check.assert_called_once_with(runtime.hass, runtime.entry)
    assert runtime.events.index("fetch") < runtime.events.index("forward")
    assert runtime.events.count("fetch") == 1
    assert runtime.events.count("connect") == 1
    coordinator = runtime.entry.runtime_data.coordinator
    assert runtime.entities[0] == ("wallbox_energy", coordinator)


@pytest.mark.asyncio
async def test_coordinators_get_the_config_entry(runtime, monkeypatch):
    """Passed explicitly, not through Home Assistant's ContextVar."""
    # No wallbox status on /deviceMessages: a second coordinator polls it.
    monkeypatch.setattr(sensor, "_find_wallbox_source", Mock(return_value=None))
    for name in ("WallboxModeSensor", "WallboxStatusSensor"):
        monkeypatch.setattr(sensor, name, Mock())
    runtime.entry.async_create_background_task = Mock(
        side_effect=lambda hass, coro, name: coro.close())
    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    assert len(runtime.coordinators) == 2
    assert all(c.config_entry is runtime.entry for c in runtime.coordinators)


@pytest.mark.asyncio
async def test_setup_registers_no_update_listener(runtime):
    """Changed options reload through OptionsFlowWithReload.

    Home Assistant raises an error when such a flow ends while the entry
    has an update listener.
    """
    from homeassistant.config_entries import OptionsFlowWithReload

    from custom_components.enpal_webparser.config_flow import EnpalOptionsFlowHandler

    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.entry.add_update_listener.assert_not_called()
    assert issubclass(EnpalOptionsFlowHandler, OptionsFlowWithReload)


@pytest.mark.asyncio
async def test_partial_platform_failure_unloads_and_closes(runtime):
    runtime.fail_forward = RuntimeError("platform setup failed")
    with pytest.raises(RuntimeError, match="platform setup failed"):
        await integration.async_setup_entry(runtime.hass, runtime.entry)

    runtime.hass.config_entries.async_unload_platforms.assert_awaited_once()
    assert all(client.closed for client in runtime.clients)
    assert all(coordinator.stopped for coordinator in runtime.coordinators)


@pytest.mark.asyncio
async def test_cancelled_setup_unloads_and_preserves_cancellation(runtime):
    runtime.fail_forward = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await integration.async_setup_entry(runtime.hass, runtime.entry)

    runtime.hass.config_entries.async_unload_platforms.assert_awaited_once()
    assert all(client.closed for client in runtime.clients)
    assert all(coordinator.stopped for coordinator in runtime.coordinators)


@pytest.mark.asyncio
async def test_successful_retry_after_connection_failure(runtime):
    runtime.fail_connect = True
    with pytest.raises(ConfigEntryNotReady):
        await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.fail_connect = False

    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    coordinator = runtime.entry.runtime_data.coordinator
    assert coordinator.data


@pytest.mark.asyncio
async def test_unload_stops_polling_before_closing_clients(runtime):
    await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.events.clear()

    assert await integration.async_unload_entry(runtime.hass, runtime.entry)
    assert runtime.events.index("unload") < runtime.events.index("shutdown")
    assert runtime.events.index("shutdown") < runtime.events.index("close")
    assert runtime.entry.runtime_data.coordinator is None
    assert runtime.entry.runtime_data.wallbox_client is None


@pytest.mark.asyncio
async def test_failed_unload_leaves_running_clients_available(runtime):
    await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)

    assert not await integration.async_unload_entry(runtime.hass, runtime.entry)
    assert all(not client.closed for client in runtime.clients)
    assert all(not coordinator.stopped for coordinator in runtime.coordinators)


@pytest.mark.asyncio
async def test_unload_does_not_close_another_entry(runtime):
    await integration.async_setup_entry(runtime.hass, runtime.entry)
    other_client = runtime.new_client()
    other_coordinator = SimpleNamespace(async_shutdown=AsyncMock())
    other_entry = SimpleNamespace(
        entry_id="another-entry",
        runtime_data=EnpalRuntimeData(
            platforms=["sensor"], api_client=other_client, coordinator=other_coordinator
        ),
    )

    assert await integration.async_unload_entry(runtime.hass, runtime.entry)
    assert not other_client.closed
    other_coordinator.async_shutdown.assert_not_awaited()
    assert other_entry.runtime_data.coordinator is other_coordinator


@pytest.mark.asyncio
async def test_update_without_values_counts_as_failed(runtime):
    """An empty page or query must not replace the values (entities would freeze)."""
    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime_data = runtime.entry.runtime_data
    coordinator = runtime_data.coordinator

    async def empty_fetch():
        return {"sensors": [], "source": "websocket"}

    runtime_data.api_client.fetch_data = empty_fetch
    stale = await coordinator.update_method()
    assert [(s["value"], s["stale"]) for s in stale] == [(100.0, True)]


@pytest.mark.asyncio
async def test_first_update_without_values_retries_setup(runtime, monkeypatch):
    async def empty_fetch(self):
        return {"sensors": [], "source": "websocket"}

    monkeypatch.setattr(runtime.new_client, "fetch_data", empty_fetch)
    with pytest.raises(ConfigEntryNotReady, match="No sensor values"):
        await integration.async_setup_entry(runtime.hass, runtime.entry)
    runtime.hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.asyncio
async def test_setup_does_not_log_the_influx_token(runtime, caplog):
    runtime.entry.options["influx_token"] = "secret-influx-token"
    caplog.set_level(logging.DEBUG, logger="custom_components.enpal_webparser")

    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    assert "secret-influx-token" not in caplog.text


@pytest.mark.asyncio
async def test_short_outage_keeps_flagged_values_then_fails(runtime, monkeypatch):
    """Last known values bridge a few intervals only (interval 60 s -> 180 s)."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(
        last_known_data, "time", SimpleNamespace(monotonic=lambda: clock["t"])
    )
    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    coordinator = runtime.entry.runtime_data.coordinator
    client = runtime.entry.runtime_data.api_client

    async def broken_fetch():
        raise ConnectionError("box unreachable")

    client.fetch_data = broken_fetch

    clock["t"] = 1060
    stale = await coordinator.update_method()
    assert [(s["value"], s["stale"]) for s in stale] == [(100.0, True)]

    # A push in between is new data and restarts the grace.
    clock["t"] = 1100
    await client.callback({"sensors": [{"name": "wallbox_energy", "value": 101.0}]})
    assert coordinator.last_update_success is True

    clock["t"] = 1250
    stale = await coordinator.update_method()
    assert [(s["value"], s["stale"]) for s in stale] == [(101.0, True)]

    clock["t"] = 1290
    with pytest.raises(UpdateFailed, match="no new data for 190 s"):
        await coordinator.update_method()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["cancelled", "error"])
async def test_enpal_api_client_is_closed_when_the_start_fails(monkeypatch, failure):
    """A cancelled or failed setup must not leave the reconnecting runner behind."""
    from custom_components.enpal_webparser import enpal_api_keys
    from custom_components.enpal_webparser.api import enpal_api_client

    started = asyncio.Event()
    closed = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def connect(self):
            started.set()
            if failure == "error":
                raise RuntimeError("boom")
            await asyncio.Event().wait()  # the box never completes the snapshot

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(enpal_api_client, "EnpalLocalApiClient", FakeClient)
    monkeypatch.setattr(integration, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(enpal_api_keys, "make_key_tracker", lambda hass, entry_id: None)
    entry = SimpleNamespace(
        entry_id="e1", data={"psk": "ab" * 32},
        options={"url": "http://192.168.1.50/deviceMessages"},
    )

    task = asyncio.create_task(integration._async_start_enpal_api(None, entry))
    await started.wait()
    if failure == "cancelled":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(RuntimeError, match="boom"):
            await task
    assert closed == [True]


# ---------------------------------------------------------------------------
# Config entry migration (1.1 -> 1.2)
# ---------------------------------------------------------------------------

def _migration_entry(version, minor_version, options):
    return SimpleNamespace(
        entry_id="e1", version=version, minor_version=minor_version, options=options
    )


@pytest.mark.asyncio
async def test_migration_removes_stale_options():
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=Mock()))
    entry = _migration_entry(1, 1, {
        "url": "http://192.168.1.50/deviceMessages", "interval": 60,
        "groups": ["Battery"], "excluded_groups": ["Wallbox"], "timeout": 30,
        "use_wallbox_addon": True,
    })

    assert await integration.async_migrate_entry(hass, entry)
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        options={
            "url": "http://192.168.1.50/deviceMessages", "interval": 60,
            "data_source": "html",
        },
        minor_version=3,
    )


@pytest.mark.asyncio
async def test_migration_to_1_3_drops_the_wallbox_switch():
    """The wallbox is set up when the box reports one; the option is gone."""
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=Mock()))
    options = {"url": "http://192.168.1.50/deviceMessages", "interval": 60,
               "data_source": "enpal_api", "use_wallbox": False,
               "wallbox_status_source": "status_wallbox_connector_1"}
    entry = _migration_entry(1, 2, options)
    assert await integration.async_migrate_entry(hass, entry)
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        options={"url": "http://192.168.1.50/deviceMessages", "interval": 60,
                 "data_source": "enpal_api",
                 "wallbox_status_source": "status_wallbox_connector_1"},
        minor_version=3,
    )


@pytest.mark.asyncio
async def test_migration_keeps_current_entries_and_rejects_newer_ones():
    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=Mock()))
    assert await integration.async_migrate_entry(hass, _migration_entry(1, 3, {"interval": 60}))
    hass.config_entries.async_update_entry.assert_not_called()
    assert not await integration.async_migrate_entry(hass, _migration_entry(2, 1, {}))


def test_new_entries_are_created_as_version_1_3():
    from custom_components.enpal_webparser.config_flow import EnpalConfigFlow

    assert (EnpalConfigFlow.VERSION, EnpalConfigFlow.MINOR_VERSION) == (1, 3)


def test_only_one_enpal_box_per_installation():
    """Home Assistant refuses a second entry (manifest key single_config_entry).

    Unique ids and device identifiers are not per entry: the entities of a
    second box collided with those of the first.
    """
    import json
    from pathlib import Path

    manifest = Path(integration.__file__).parent / "manifest.json"
    assert json.loads(manifest.read_text(encoding="utf-8"))["single_config_entry"] is True


@pytest.mark.asyncio
async def test_removed_entry_takes_its_repair_issues_along(monkeypatch):
    from custom_components.enpal_webparser import enpal_api_keys

    deleted = []
    monkeypatch.setattr(enpal_api_keys, "async_remove_key_store", AsyncMock())
    monkeypatch.setattr("homeassistant.helpers.issue_registry.async_delete_issue",
                        lambda hass, domain, issue_id: deleted.append((domain, issue_id)))
    await integration.async_remove_entry(MagicMock(), SimpleNamespace(entry_id="e1"))
    assert sorted(i for _, i in deleted) == [
        "enpal_api_available_e1", "html_mode_unsupported_firmware_e1",
        "legacy_wallbox_addon_e1", "wallbox_status_source_missing_e1"]
    assert {d for d, _ in deleted} == {"enpal_webparser"}


@pytest.mark.asyncio
async def test_no_wallbox_entities_until_the_box_reports_a_wallbox(runtime, monkeypatch):
    """No wallbox option: without wallbox values nothing is set up or polled;
    once they arrive (8.51 pushes them after the setup) the wallbox follows."""
    monkeypatch.setattr(sensor, "_find_wallbox_source", Mock(return_value=None))
    for name in ("WallboxModeSensor", "WallboxStatusSensor"):
        monkeypatch.setattr(sensor, name, Mock(return_value=name))
    deleted = []
    monkeypatch.setattr(sensor.ir, "async_delete_issue",
                        lambda hass, domain, issue_id: deleted.append(issue_id))
    sent = []
    monkeypatch.setattr(sensor, "async_dispatcher_send", lambda hass, signal: sent.append(signal))
    runtime.entry.async_create_background_task = Mock(
        side_effect=lambda hass, coro, name: coro.close())
    runtime.sensors = [{"name": "Inverter: Power DC Total", "value": 5, "group": "Inverter"}]

    assert await integration.async_setup_entry(runtime.hass, runtime.entry)
    assert len(runtime.coordinators) == 1  # no wallbox polling
    assert "WallboxStatusSensor" not in runtime.entities
    assert "wallbox_status_source_missing_test-entry" in deleted
    assert sent == [] and not runtime.entry.runtime_data.wallbox_ready

    coordinator = runtime.entry.runtime_data.coordinator
    coordinator.data = [*coordinator.data,
                        {"name": "Status Wallbox Connector 1", "value": "Available",
                         "group": "Wallbox"}]
    for listener in runtime.listeners:
        listener()
    assert "WallboxStatusSensor" in runtime.entities
    assert sent == ["enpal_wallbox_ready_test-entry"]
    assert runtime.entry.runtime_data.wallbox_ready
    for listener in runtime.listeners:  # only once
        listener()
    assert sent == ["enpal_wallbox_ready_test-entry"]
