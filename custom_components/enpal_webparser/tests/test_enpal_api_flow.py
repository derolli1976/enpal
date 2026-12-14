#
# Tests for Enpal Webparser - PSK setup steps of the Enpal API (enpal_api_flow.py)
#
# The steps run in a minimal flow stand-in (form/menu results as dicts)
# against the in-process mock box, so enrolment, window handling, manual
# key entry and the error mapping are exercised end to end.
#
# To run: pytest custom_components/enpal_webparser/tests/test_enpal_api_flow.py
#

import asyncio
import json
import os
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock

import aiohttp
import pytest
import pytest_asyncio

from custom_components.enpal_webparser import enpal_api_flow
from custom_components.enpal_webparser.api.enpal_api_client import (
    ApiNotSupported,
    CannotConnect,
    EnrolmentClosed,
    HandshakeDropped,
    PskAuthFailed,
    PskNotConfigured,
    ProtocolError,
    SessionLimitReached,
)
from custom_components.enpal_webparser.config_flow import (
    DATA_SOURCES,
    redact_options,
)
from custom_components.enpal_webparser.enpal_api_flow import (
    FIELD_PSK,
    EnpalApiPskFlowMixin,
    error_key,
    format_remaining,
)

from .enpal_api_mock import MockEnpalBox

PSK = bytes(range(32))
TRANSLATIONS = Path(__file__).parent.parent / "translations"


class _Flow(EnpalApiPskFlowMixin):
    def __init__(self, host):
        self.hass = MagicMock()
        self.hass.async_create_task = lambda coro, *args, **kwargs: asyncio.create_task(coro)
        self._api_host = host
        self.done = None

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def async_show_menu(self, **kwargs):
        return {"type": "menu", **kwargs}

    def async_show_progress(self, **kwargs):
        return {"type": "progress", **kwargs}

    def async_show_progress_done(self, *, next_step_id):
        # Like Home Assistant: the next step is carried as step_id.
        return {"type": "progress_done", "step_id": next_step_id}

    async def _async_api_psk_done(self, psk_hex, new_key):
        self.done = (psk_hex, new_key)
        return {"type": "done"}

    async def _async_api_psk_shown(self):
        return {"type": "shown"}


async def window_check(flow):
    """OK in the window check, then drive the progress view as HA does.

    Returns the form that follows: the confirm step or the window check
    again with its error.
    """
    result = await flow.async_step_api_psk_enrol({})
    while result["type"] == "progress":
        assert result["progress_action"] == "api_psk_wait"
        await asyncio.wait([result["progress_task"]])
        result = await flow.async_step_api_psk_enrol()
    assert result["type"] == "progress_done"
    return await getattr(flow, f"async_step_{result['step_id']}")()


@pytest_asyncio.fixture
async def session(monkeypatch):
    async with aiohttp.ClientSession() as client_session:
        monkeypatch.setattr(enpal_api_flow, "async_get_clientsession", lambda hass: client_session)
        yield client_session


def test_error_keys():
    assert error_key(ApiNotSupported()) == "api_not_supported"
    assert error_key(PskNotConfigured()) == "psk_not_configured"
    assert error_key(PskAuthFailed()) == "psk_auth_failed"
    assert error_key(EnrolmentClosed()) == "enrol_window_closed"
    assert error_key(CannotConnect()) == "cannot_connect"
    assert error_key(HandshakeDropped()) == "cannot_connect"
    assert error_key(SessionLimitReached()) == "session_limit"
    assert error_key(ProtocolError()) == "api_protocol_error"


def test_format_remaining():
    assert format_remaining(540) == "9:00"
    assert format_remaining(61) == "1:01"
    assert format_remaining(-5) == "0:00"


@pytest.mark.asyncio
async def test_menu_offers_enrolment_and_manual_key():
    result = await _Flow("192.168.1.50").async_step_api_psk()
    assert result["type"] == "menu"
    assert result["menu_options"] == ["api_psk_enrol", "api_psk_manual"]


@pytest.mark.asyncio
async def test_enrolment_happy_path(session):
    async with MockEnpalBox(psk=None, enrol_window=480) as box:
        flow = _Flow(box.host)
        result = await flow.async_step_api_psk_enrol()
        assert result["step_id"] == "api_psk_enrol" and not result["errors"]

        result = await window_check(flow)
        assert result["step_id"] == "api_psk_enrol_confirm"
        assert result["description_placeholders"]["remaining"] == "8:00"

        result = await flow.async_step_api_psk_enrol_confirm({})
        assert result == {"type": "done"}
        assert flow.done == (box.psk.hex(), True)


@pytest.mark.asyncio
async def test_enrolment_window_closed(session):
    async with MockEnpalBox(psk=PSK, enrol_window=0) as box:
        flow = _Flow(box.host)
        result = await window_check(flow)
        assert result["step_id"] == "api_psk_enrol"
        assert result["errors"] == {"base": "enrol_window_closed"}
        assert flow.done is None


@pytest.mark.asyncio
async def test_enrolment_window_closes_before_confirm(session):
    async with MockEnpalBox(psk=PSK, enrol_window=30) as box:
        flow = _Flow(box.host)
        await window_check(flow)
        box.enrol_window = 0
        result = await flow.async_step_api_psk_enrol_confirm({})
        assert result["errors"] == {"base": "enrol_window_closed"}
        assert result["description_placeholders"]["remaining"] == "0:00"
        assert box.psk == PSK


@pytest.mark.asyncio
async def test_enrolment_box_unreachable(session):
    flow = _Flow("127.0.0.1:1")
    result = await window_check(flow)
    assert result["errors"] == {"base": "cannot_connect"}


async def _offline_box_port() -> int:
    """A local port the mock box can come up on later (nothing listens yet)."""
    box = await MockEnpalBox(psk=PSK).start()
    port = box._server.port
    await box.close()
    return port


@pytest.mark.asyncio
async def test_window_check_retry_once_box_is_up(session):
    # OK while the box is still starting, then OK again in the same form.
    port = await _offline_box_port()
    flow = _Flow(f"127.0.0.1:{port}")
    result = await window_check(flow)
    assert result["step_id"] == "api_psk_enrol"
    assert result["errors"] == {"base": "cannot_connect"}

    box = await MockEnpalBox(psk=PSK, enrol_window=300).start(port=port)
    try:
        result = await window_check(flow)
        assert result["step_id"] == "api_psk_enrol_confirm" and not result["errors"]
        assert result["description_placeholders"]["remaining"] == "5:00"
        assert await flow.async_step_api_psk_enrol_confirm({}) == {"type": "done"}
        assert flow.done == (box.psk.hex(), True)
    finally:
        await box.close()


@pytest.mark.asyncio
async def test_window_check_waits_for_a_starting_box(session):
    # OK right after power-on: the box answers ping but not yet HTTP. The
    # step keeps asking and goes on once the box is up and the window open.
    port = await _offline_box_port()
    flow = _Flow(f"127.0.0.1:{port}")
    result = await flow.async_step_api_psk_enrol({})
    assert result["type"] == "progress"
    assert result["description_placeholders"] == {"host": f"127.0.0.1:{port}"}
    task = result["progress_task"]
    await asyncio.sleep(0.3)
    assert not task.done()
    # HA shows the progress again while the task runs.
    assert (await flow.async_step_api_psk_enrol())["type"] == "progress"
    box = await MockEnpalBox(psk=PSK, enrol_window=0).start(port=port)
    try:
        await asyncio.sleep(0.15)
        box.enrol_window = 300  # opens shortly after the web server is up
        await asyncio.wait_for(asyncio.wait([task]), 3)
        result = await flow.async_step_api_psk_enrol()
        assert result == {"type": "progress_done", "step_id": "api_psk_enrol_confirm"}
        result = await flow.async_step_api_psk_enrol_confirm()
        assert result["description_placeholders"]["remaining"] == "5:00"
    finally:
        await box.close()


@pytest.mark.asyncio
async def test_window_check_gives_up_on_a_closed_window(session):
    # Box up for long, window closed: only the short wait, then the error.
    async with MockEnpalBox(psk=PSK, enrol_window=0) as box:
        flow = _Flow(box.host)
        loop = asyncio.get_running_loop()
        start = loop.time()
        result = await window_check(flow)
        assert result["errors"] == {"base": "enrol_window_closed"}
        assert loop.time() - start < 1.0  # ENROL_WAIT_OPEN, not ..._UNREACHABLE


@pytest.mark.asyncio
async def test_confirm_with_box_offline_returns_to_window_check(session):
    # The box went away between the window check and the confirm: the
    # remaining time is unknown, so no "0:00"; the form goes back to the
    # window check, whose OK starts over from there.
    port = await _offline_box_port()
    flow = _Flow(f"127.0.0.1:{port}")
    flow._api_window = 300
    result = await flow.async_step_api_psk_enrol_confirm({})
    assert result["step_id"] == "api_psk_enrol"
    assert result["errors"] == {"base": "cannot_connect"}
    assert "remaining" not in result["description_placeholders"]
    assert flow.done is None

    box = await MockEnpalBox(psk=PSK, enrol_window=0).start(port=port)
    try:
        # Box up, window not open yet.
        result = await window_check(flow)
        assert result["errors"] == {"base": "enrol_window_closed"}
        box.enrol_window = 240
        result = await window_check(flow)
        assert result["description_placeholders"]["remaining"] == "4:00"
        assert await flow.async_step_api_psk_enrol_confirm({}) == {"type": "done"}
        assert flow.done == (box.psk.hex(), True)
    finally:
        await box.close()


@pytest.mark.parametrize("lang", ["en", "de"])
def test_unreachable_texts_ask_to_confirm_again(lang):
    # The same text in setup, options and the repair dialog, each saying
    # that confirming again helps once the box has started.
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    sections = (data["config"]["error"], data["options"]["error"],
                data["issues"]["enpal_api_available"]["fix_flow"]["error"])
    again = {"en": "confirm again", "de": "erneut bestätigen"}[lang]
    for key in ("cannot_connect", "enrol_window_closed"):
        texts = {section[key] for section in sections}
        assert len(texts) == 1, key
        assert again in texts.pop(), key


@pytest.mark.parametrize("lang", ["en", "de"])
def test_wait_for_box_progress_is_translated(lang):
    # Setup, options and the repair dialog show the same progress text.
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    flows = (data["config"], data["options"], data["issues"]["enpal_api_available"]["fix_flow"])
    texts = {flow["progress"]["api_psk_wait"] for flow in flows}
    assert len(texts) == 1
    assert "{host}" in texts.pop()


@pytest.mark.asyncio
async def test_manual_key_is_verified(session):
    async with MockEnpalBox(psk=PSK) as box:
        flow = _Flow(box.host)
        result = await flow.async_step_api_psk_manual({FIELD_PSK: PSK.hex().upper()})
        assert result == {"type": "done"}
        assert flow.done == (PSK.hex(), False)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["", "abc", "zz" * 32, "ab" * 33])
async def test_manual_key_format(session, value):
    flow = _Flow("127.0.0.1:1")
    result = await flow.async_step_api_psk_manual({FIELD_PSK: value})
    assert result["errors"] == {FIELD_PSK: "invalid_psk_format"}


@pytest.mark.asyncio
async def test_manual_wrong_key(session):
    async with MockEnpalBox(psk=PSK) as box:
        flow = _Flow(box.host)
        result = await flow.async_step_api_psk_manual({FIELD_PSK: os.urandom(32).hex()})
        assert result["errors"] == {"base": "psk_auth_failed"}
        assert flow.done is None


@pytest.mark.asyncio
async def test_manual_key_box_without_psk(session):
    async with MockEnpalBox(psk=None) as box:
        flow = _Flow(box.host)
        result = await flow.async_step_api_psk_manual({FIELD_PSK: PSK.hex()})
        assert result["errors"] == {"base": "psk_not_configured"}


@pytest.mark.asyncio
async def test_show_step_displays_key_once():
    flow = _Flow("192.168.1.50")
    flow._api_shown_psk = PSK.hex()
    result = await flow.async_step_api_psk_show()
    assert result["description_placeholders"]["psk"] == PSK.hex()
    assert await flow.async_step_api_psk_show({}) == {"type": "shown"}
    assert flow._api_shown_psk is None


def test_data_source_choices_are_translated():
    # The official interface first, then the unofficial and legacy ones.
    assert DATA_SOURCES == ["auto", "enpal_api", "websocket", "influxdb", "html"]
    marks = {"en": ("official", "unofficial", "legacy"),
             "de": ("offiziell", "inoffiziell", "Legacy")}
    for lang in ("en", "de"):
        data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
        labels = data["selector"]["data_source"]["options"]
        assert list(labels) == DATA_SOURCES
        official, unofficial, legacy = marks[lang]
        assert labels["enpal_api"].startswith("Enpal API (" + official)
        assert unofficial in labels["websocket"] and unofficial in labels["influxdb"]
        assert legacy in labels["html"]
        assert "Enpal API" in labels["auto"]
        assert set(data["selector"]["setup_mode"]["options"]) == {"discover", "manual"}
        assert data["selector"]["discovered_device"]["options"]["manual"]
        assert data["selector"]["api_psk_action"]["options"]["renew"]
        assert data["config"]["step"]["configure"]["data"]["data_source"]
        assert data["options"]["step"]["init"]["data"]["data_source"]


def test_redact_options():
    redacted = redact_options({"influx_token": "t", "api_psk": "x", "url": "http://a"})
    assert redacted == {"influx_token": "**REDACTED**", "api_psk": "**REDACTED**",
                        "url": "http://a"}


@pytest.mark.parametrize("lang", ["en", "de"])
def test_translations_cover_all_steps_and_errors(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    for section in ("config", "options"):
        steps = data[section]["step"]
        for step in ("api_psk", "api_psk_enrol", "api_psk_enrol_confirm",
                     "api_psk_manual", "api_psk_show"):
            assert steps[step]["title"], (section, step)
        for error in ("enrol_window_closed", "cannot_connect", "api_not_supported",
                      "psk_not_configured", "psk_auth_failed", "api_protocol_error",
                      "invalid_psk_format"):
            assert data[section]["error"][error], (section, error)
    assert "{psk}" in data["config"]["create_entry"]["enpal_api_new_psk"]
    assert data["config"]["step"]["reauth_confirm"]["title"]
    assert data["options"]["step"]["api_psk_renew"]["data"]["confirm"]
    for error in ("renew_not_confirmed", "renew_needs_connection", "renew_failed"):
        assert data["options"]["error"][error]


# ---------------------------------------------------------------------------
# Reauth completion: store at once, reload exactly once when the flow ends
# (a reload aborts running reauth flows; found in the end-to-end test)
# ---------------------------------------------------------------------------

def _reauth_flow():
    from custom_components.enpal_webparser.config_flow import EnpalConfigFlow

    flow = EnpalConfigFlow()
    flow.hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {"use_options_flow": True, "psk": "00" * 32}
    flow._get_reauth_entry = lambda: entry
    flow.context = {"source": "reauth"}
    return flow, entry


@pytest.mark.asyncio
async def test_reauth_new_key_is_stored_and_reload_deferred():
    flow, entry = _reauth_flow()
    result = await flow._async_api_psk_done("ab" * 32, new_key=True)
    assert result["step_id"] == "api_psk_show"
    flow.hass.config_entries.async_update_entry.assert_called_once()
    assert flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]["psk"] == "ab" * 32
    flow.hass.config_entries.async_schedule_reload.assert_not_called()


@pytest.mark.asyncio
async def test_reauth_closed_dialog_reloads_once():
    flow, entry = _reauth_flow()
    await flow._async_api_psk_done("ab" * 32, new_key=True)
    flow.async_remove()
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")
    flow.async_remove()
    flow.hass.config_entries.async_schedule_reload.assert_called_once()


@pytest.mark.asyncio
async def test_reauth_submitted_dialog_reloads_once():
    flow, entry = _reauth_flow()
    await flow._async_api_psk_done("ab" * 32, new_key=True)
    result = await flow._async_api_psk_shown()
    assert result["type"] == "abort" and result["reason"] == "reauth_successful"
    flow.async_remove()
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_reauth_manual_key_reloads_once():
    flow, entry = _reauth_flow()
    result = await flow._async_api_psk_done("cd" * 32, new_key=False)
    assert result["reason"] == "reauth_successful"
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


def _options_flow(entry):
    """Options flow as Home Assistant runs it: the entry comes from hass."""
    from custom_components.enpal_webparser import config_flow

    flow = config_flow.EnpalConfigFlow.async_get_options_flow(entry)
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_known_entry.side_effect = (
        lambda entry_id: entry if entry_id == entry.entry_id else None)
    flow.handler = entry.entry_id
    return flow


def test_options_flow_takes_the_entry_from_home_assistant():
    entry = MagicMock()
    entry.entry_id = "e1"
    flow = _options_flow(entry)
    assert not hasattr(flow, "_config_entry")
    assert flow.config_entry is entry


def _options_flow_with_entry(changed: bool):
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {"use_options_flow": True, "psk": "00" * 32}
    flow = _options_flow(entry)
    flow.hass.config_entries.async_update_entry.return_value = changed
    flow._pending_options = {"url": "http://192.168.1.50/deviceMessages",
                             "data_source": "enpal_api", "interval": 60}
    return flow


@pytest.mark.asyncio
async def test_options_flow_new_key_reloads_at_once():
    """Home Assistant reloads only for changed options, and a closed dialog
    never ends the flow: the running client must stop using the old key."""
    flow = _options_flow_with_entry(changed=True)
    result = await flow._async_api_psk_done("ab" * 32, new_key=True)
    assert result["step_id"] == "api_psk_show"
    assert flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]["psk"] == "ab" * 32
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_options_flow_switch_with_manual_key_reloads_once():
    """F9: key and options are stored together and reloaded once; the flow
    ends with the same options, so Home Assistant does not reload again."""
    flow = _options_flow_with_entry(changed=True)
    result = await flow._async_api_psk_done("ab" * 32, new_key=False)
    kwargs = flow.hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["options"] == flow._pending_options
    assert result["type"] == "create_entry" and result["data"] == kwargs["options"]
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_options_flow_same_key_does_not_reload():
    flow = _options_flow_with_entry(changed=False)
    result = await flow._async_api_psk_done("00" * 32, new_key=False)
    assert result["type"] == "create_entry"
    flow.hass.config_entries.async_schedule_reload.assert_not_called()


# ---------------------------------------------------------------------------
# Setup choices: translated selectors, "none of these" leads to manual entry
# ---------------------------------------------------------------------------

def _config_flow():
    from custom_components.enpal_webparser.config_flow import EnpalConfigFlow

    flow = EnpalConfigFlow()
    flow.hass = MagicMock()
    flow.context = {"source": "user"}
    flow.flow_id = "f1"
    flow.handler = "enpal_webparser"
    flow.hass.async_create_task = lambda coro, *args, **kwargs: asyncio.create_task(coro)
    return flow


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", ["manual", "none"])
async def test_discovery_manual_choice_opens_url_entry(choice):
    flow = _config_flow()
    flow._discovered_devices = ["http://192.168.1.50/deviceMessages"]
    result = await flow.async_step_discovery_result({"discovered_device": choice})
    assert result["step_id"] == "manual"
    assert not result.get("errors")


@pytest.mark.asyncio
async def test_choice_lists_use_translation_keys():
    from homeassistant.helpers.selector import SelectSelector

    flow = _config_flow()
    result = await flow.async_step_user()
    selector = result["data_schema"].schema[next(iter(result["data_schema"].schema))]
    assert isinstance(selector, SelectSelector)
    assert selector.config["translation_key"] == "setup_mode"

    flow._discovered_devices = ["http://192.168.1.50/deviceMessages"]
    result = await flow.async_step_discovery_result()
    selector = result["data_schema"].schema[next(iter(result["data_schema"].schema))]
    assert selector.config["translation_key"] == "discovered_device"
    assert [o["value"] for o in selector.config["options"]] == [
        "http://192.168.1.50/deviceMessages", "manual"]


@pytest.mark.asyncio
async def test_wallbox_sources_from_api_client_without_http():
    from custom_components.enpal_webparser.config_flow import get_wallbox_source_options

    from custom_components.enpal_webparser.api.enpal_api_client import EnpalLocalApiClient

    client = MagicMock(spec=EnpalLocalApiClient)
    client.sensors.return_value = [
        {"name": "Status Wallbox Connector 1", "group": "Wallbox"},
        {"name": "Wallbox: Mode Charge Connector 1", "group": "Wallbox"},
        {"name": "Inverter: Power DC Total", "group": "Inverter"},
    ]
    from custom_components.enpal_webparser.runtime import EnpalRuntimeData

    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = SimpleNamespace(
        runtime_data=EnpalRuntimeData(platforms=["sensor"], api_client=client),
        # A stored source the client does not list stays selectable.
        options={"wallbox_mode_source": "mode_picked_earlier"},
    )
    options = await get_wallbox_source_options(hass, "http://unused/deviceMessages", "e1")
    assert set(options) == {"auto", "status_wallbox_connector_1",
                            "wallbox_mode_charge_connector_1", "mode_picked_earlier"}


async def _run_discovery(flow):
    """Progress view, scan task, progress done: the steps Home Assistant runs."""
    result = await flow.async_step_discovery()
    assert result["type"] == "progress" and result["progress_action"] == "discovery"
    await asyncio.wait([flow._discovery_task])
    result = await flow.async_step_discovery()
    assert result["type"] == "progress_done"
    assert result["step_id"] == "discovery_result"
    return await flow.async_step_discovery_result()


@pytest.mark.asyncio
async def test_discovery_runs_as_progress_task_once_per_flow(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    calls = []

    async def _scan(hass, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(config_flow, "quick_discover_enpal_devices", _scan)
    monkeypatch.setattr(config_flow, "discover_enpal_devices", _scan)
    flow = _config_flow()
    result = await _run_discovery(flow)
    assert result["step_id"] == "discovery_result"
    assert result["errors"] == {"base": "no_devices_found"}
    # quick scan, then the full scan that stops at the first box
    assert calls == [{}, {"stop_after_first": True}]
    result = await flow.async_step_discovery_result({"discovered_device": "manual"})
    assert result["step_id"] == "manual"
    assert len(calls) == 2  # no new scan on submit


@pytest.mark.asyncio
async def test_discovery_lists_the_found_box(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    async def _quick(hass):
        return ["http://192.168.2.70/"]

    monkeypatch.setattr(config_flow, "quick_discover_enpal_devices", _quick)
    flow = _config_flow()
    result = await _run_discovery(flow)
    assert result["description_placeholders"] == {"discovered_count": "1"}
    selector = result["data_schema"].schema[next(iter(result["data_schema"].schema))]
    assert [o["value"] for o in selector.config["options"]] == ["http://192.168.2.70/", "manual"]
    assert selector.config["options"][0]["label"] == "http://192.168.2.70/"


@pytest.mark.asyncio
async def test_discovery_shows_the_address_of_the_box(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    async def _quick(hass):
        return ["http://192.168.1.50/deviceMessages"]

    monkeypatch.setattr(config_flow, "quick_discover_enpal_devices", _quick)
    result = await _run_discovery(_config_flow())
    selector = result["data_schema"].schema[next(iter(result["data_schema"].schema))]
    assert selector.config["options"][0] == {
        "value": "http://192.168.1.50/deviceMessages", "label": "192.168.1.50"}


@pytest.mark.asyncio
async def test_failing_discovery_offers_manual_entry(monkeypatch, caplog):
    from custom_components.enpal_webparser import config_flow

    async def _boom(hass):
        raise RuntimeError("boom")

    monkeypatch.setattr(config_flow, "quick_discover_enpal_devices", _boom)
    flow = _config_flow()
    result = await _run_discovery(flow)
    assert result["errors"] == {"base": "no_devices_found"}
    assert "Discovery failed" in caplog.text


@pytest.mark.asyncio
async def test_closing_the_dialog_cancels_the_scan(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    async def _slow(hass):
        await asyncio.sleep(10)
        return []

    monkeypatch.setattr(config_flow, "quick_discover_enpal_devices", _slow)
    flow = _config_flow()
    await flow.async_step_discovery()
    task = flow._discovery_task
    flow.async_remove()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_wallbox_source_selector_translates_auto_only():
    from custom_components.enpal_webparser.config_flow import wallbox_source_selector

    selector = wallbox_source_selector({"auto": "Auto", "status_wallbox_connector_1": "Status Wallbox Connector 1"})
    assert selector.config["translation_key"] == "wallbox_source"
    assert selector.config["options"][1] == {"value": "status_wallbox_connector_1",
                                             "label": "Status Wallbox Connector 1"}
    for lang in ("en", "de"):
        data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
        assert data["selector"]["wallbox_source"]["options"]["auto"]


# ---------------------------------------------------------------------------
# Boxes without /deviceMessages, add-on hint
# ---------------------------------------------------------------------------

async def _status_only_server(with_page: bool, status_body: str = "0"):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    app = web.Application()

    async def _status(request):
        return web.Response(text=status_body)

    async def _start_page(request):
        return web.Response(
            text="<html><head><title>Smart Energy Manager</title></head><body>"
                 "<h1 class='bigger-text product-name'>Smart Energy Manager</h1></body></html>",
            content_type="text/html",
        )

    app.router.add_get("/api/psk/status", _status)
    if with_page:
        app.router.add_get("/", _start_page)
    server = TestServer(app)
    await server.start_server()
    return server


@pytest.mark.asyncio
@pytest.mark.parametrize("with_page, expected", [(True, (True, False)), (False, (False, True))])
async def test_detect_box_interfaces(session, monkeypatch, with_page, expected):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    server = await _status_only_server(with_page)
    try:
        url = f"http://{server.host}:{server.port}/deviceMessages"
        assert await config_flow.detect_box_interfaces(MagicMock(), url) == expected
        assert await config_flow.validate_enpal_url(MagicMock(), url) is True
    finally:
        await server.close()


STATUS_OBJECT = ('{"smartEnergyManagerVersion": "Smart Energy Manager 9.1.0",'
                 ' "customIntegrationInterfaceVersion": "0.2.0",'
                 ' "enrolmentFor": 0, "pskConfigured": true}')


@pytest.mark.asyncio
async def test_detect_box_interfaces_with_status_object(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    server = await _status_only_server(False, STATUS_OBJECT)
    try:
        url = f"http://{server.host}:{server.port}/deviceMessages"
        assert await config_flow.detect_box_interfaces(MagicMock(), url) == (False, True)
    finally:
        await server.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("body, expected", [(STATUS_OBJECT, "9.1.0"), ("0", None)])
async def test_firmware_version_from_status_endpoint(session, monkeypatch, body, expected):
    """Without a web interface the version comes from the status endpoint."""
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    server = await _status_only_server(False, body)
    try:
        url = f"http://{server.host}:{server.port}/deviceMessages"
        assert await config_flow.get_firmware_version(MagicMock(), url) == expected
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_detect_box_interfaces_nothing_there(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    assert await config_flow.detect_box_interfaces(MagicMock(), "http://127.0.0.1:1/deviceMessages") == (False, False)


@pytest.mark.asyncio
async def test_api_only_box_preselects_enpal_api(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    server = await _status_only_server(with_page=False)
    try:
        flow = _config_flow()
        flow.hass.config.language = "de"
        result = await flow.async_step_configure({"url": f"http://{server.host}:{server.port}"})
        assert result["step_id"] == "configure"
        defaults = {str(k): k.default() for k in result["data_schema"].schema if hasattr(k, "default")}
        assert defaults["data_source"] == "enpal_api"
    finally:
        await server.close()


# ---------------------------------------------------------------------------
# No wallbox switch: the wallbox is set up when the box reports one
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_options_have_no_wallbox_switch_and_skip_the_firmware_check(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    firmware = AsyncMock(return_value="8.46.4")
    monkeypatch.setattr(config_flow, "validate_enpal_url", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "get_firmware_version", firmware)
    result, errors = await config_flow.process_user_input(
        MagicMock(), {"url": "http://192.168.1.50/deviceMessages", "interval": 60,
                      "data_source": "html"})
    assert errors == {} and "use_wallbox" not in result
    firmware.assert_not_awaited()


def test_forms_have_no_wallbox_switch():
    from custom_components.enpal_webparser.config_flow import (
        get_configure_step_schema,
        get_default_config,
        get_form_schema,
    )

    config = get_default_config({"url": "http://192.168.1.50/deviceMessages"})
    assert "use_wallbox" not in config
    for schema in (get_configure_step_schema(config), get_form_schema(config)):
        assert "use_wallbox" not in {str(key) for key in schema.schema}


def test_wallbox_sources_only_with_wallbox_sensors():
    from custom_components.enpal_webparser.config_flow import get_default_config, get_form_schema

    config = get_default_config({"url": "http://192.168.1.50/deviceMessages"})
    keys = lambda schema: {str(key) for key in schema.schema}  # noqa: E731
    assert "wallbox_status_source" not in keys(get_form_schema(config, {"auto": "Auto"}))
    assert "wallbox_status_source" in keys(get_form_schema(
        config, {"auto": "Auto", "status_wallbox_connector_1": "Status"}))


def test_forms_have_no_timeout_field():
    """The HTTP timeout option never had an effect and is gone."""
    from custom_components.enpal_webparser.config_flow import (
        get_configure_step_schema,
        get_default_config,
        get_form_schema,
    )

    config = get_default_config({"url": "http://192.168.1.50/deviceMessages", "timeout": 60})
    assert "timeout" not in config
    for schema in (get_configure_step_schema(config), get_form_schema(config)):
        assert "timeout" not in {str(key) for key in schema.schema}


@pytest.mark.parametrize("lang", ["en", "de"])
def test_wallbox_switch_texts_are_gone(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    for section, step in (("config", "configure"), ("options", "init")):
        assert "use_wallbox" not in data[section]["step"][step]["data"]
        assert "wallbox_firmware_too_old" not in data[section]["error"]


# ---------------------------------------------------------------------------
# "auto": the Enpal API first, then WebSocket, then HTML
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("api, websocket, expected", [
    (True, True, "enpal_api"), (True, False, "enpal_api"),
    (False, True, "websocket"), (False, False, "html"),
])
async def test_auto_prefers_enpal_api(session, monkeypatch, api, websocket, expected):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    detect_ws = AsyncMock(return_value=websocket)
    monkeypatch.setattr(config_flow, "detect_websocket_support", detect_ws)
    if api:
        async with MockEnpalBox(psk=None) as box:
            result = await config_flow.resolve_auto_data_source(
                MagicMock(), f"http://{box.host}/deviceMessages")
        detect_ws.assert_not_called()
    else:
        # No Enpal API: nothing answers the status request.
        result = await config_flow.resolve_auto_data_source(
            MagicMock(), "http://127.0.0.1:1/deviceMessages")
        detect_ws.assert_called_once()
    assert result == expected


@pytest.mark.asyncio
async def test_auto_in_options_resolves_to_enpal_api(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    monkeypatch.setattr(config_flow, "validate_enpal_url", AsyncMock(return_value=True))
    async with MockEnpalBox(psk=None) as box:
        result, errors = await config_flow.process_user_input(
            MagicMock(), {"url": f"http://{box.host}/deviceMessages", "interval": 60,
                          "data_source": "auto"})
    assert errors == {}
    assert result["data_source"] == "enpal_api"


@pytest.mark.asyncio
async def test_auto_in_setup_leads_to_key_setup(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value="8.53.2"))
    async with MockEnpalBox(psk=None) as box:
        flow = _config_flow()
        flow.hass.config.language = "de"
        flow._url = f"http://{box.host}/deviceMessages"
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        result = await flow.async_step_configure(
            {"interval": 60, "data_source": "auto"})
        host = box.host
    assert result["type"] == "menu" and result["step_id"] == "api_psk"
    assert flow._pending_options["data_source"] == "enpal_api"
    assert flow._api_host == host


def test_german_texts_use_informal_address():
    import re

    data = json.loads((TRANSLATIONS / "de.json").read_text(encoding="utf-8"))
    formal = []

    def _walk(node, path=""):
        if isinstance(node, dict):
            for key, value in node.items():
                _walk(value, f"{path}/{key}")
        elif isinstance(node, str) and re.search(r"\b(Sie|Ihr|Ihre|Ihren|Ihrem|Ihrer|Ihnen)\b", node):
            formal.append(path)

    _walk(data)
    assert formal == []


@pytest.mark.asyncio
async def test_wallbox_sources_ignore_other_clients(monkeypatch):
    """Other data sources may keep their client under the same key."""
    from custom_components.enpal_webparser import config_flow

    class _OtherClient:  # e.g. the WebSocket client, no sensors()
        pass

    from custom_components.enpal_webparser.runtime import EnpalRuntimeData

    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = SimpleNamespace(
        runtime_data=EnpalRuntimeData(platforms=["sensor"], api_client=_OtherClient()),
        options={},
    )
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda h: MagicMock(
        get=MagicMock(side_effect=RuntimeError("no network in test"))))
    options = await config_flow.get_wallbox_source_options(hass, "http://x/deviceMessages", "e1")
    assert options == {"auto": "Auto-detect (recommended)"}


@pytest.mark.asyncio
async def test_loaded_entry_offers_the_wallbox_sensors_of_its_coordinator(monkeypatch):
    """Firmware 8.51 in WebSocket mode: /deviceMessages has no wallbox rows
    over HTTP, the pushed values are in the coordinator."""
    from custom_components.enpal_webparser import config_flow
    from custom_components.enpal_webparser.runtime import EnpalRuntimeData

    coordinator = SimpleNamespace(data=[
        {"name": "Status Wallbox Connector 1", "group": "Wallbox"},
        {"name": "Wallbox Mode Charge Connector 1", "group": "Wallbox"},
        {"name": "Inverter: Power DC Total", "group": "Inverter"},
    ])
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = SimpleNamespace(
        runtime_data=EnpalRuntimeData(platforms=["sensor"], coordinator=coordinator),
        options={},
    )
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda h: MagicMock(
        get=MagicMock(side_effect=AssertionError("no HTTP for a loaded entry"))))
    options = await config_flow.get_wallbox_source_options(hass, "http://x/deviceMessages", "e1")
    assert set(options) == {"auto", "status_wallbox_connector_1", "wallbox_mode_charge_connector_1"}


@pytest.mark.asyncio
async def test_stored_wallbox_sources_stay_selectable_without_the_box(monkeypatch):
    """The box lists nothing while the form opens (unreachable).

    The stored sources must stay in the dropdowns, or saving the form
    replaces them with "auto".
    """
    from custom_components.enpal_webparser import config_flow

    stored = {"wallbox_mode_source": "wallbox_mode_charge_connector_1",
              "wallbox_status_source": "status_wallbox_connector_1"}
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = SimpleNamespace(
        runtime_data=None, options=stored)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda h: MagicMock(
        get=MagicMock(side_effect=RuntimeError("box unreachable"))))
    options = await config_flow.get_wallbox_source_options(hass, "http://x/deviceMessages", "e1")
    assert set(options) == {"auto", *stored.values()}


@pytest.mark.asyncio
async def test_options_without_source_fields_keep_the_stored_sources(monkeypatch):
    """Wallbox control was off when the form opened: no source fields."""
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "validate_enpal_url", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value="8.51.0"))
    stored = {"wallbox_mode_source": "wallbox_mode_charge_connector_1",
              "wallbox_status_source": "status_wallbox_connector_1"}
    result, errors = await config_flow.process_user_input(
        MagicMock(), {"url": "http://192.168.1.50/deviceMessages", "interval": 60,
                      "data_source": "html"}, stored=stored)
    assert errors == {}
    assert {key: result[key] for key in stored} == stored


@pytest.mark.asyncio
async def test_options_step_hands_the_stored_options_over(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {}
    entry.options = {"url": "http://192.168.1.50/deviceMessages", "use_wallbox": True,
                     "wallbox_status_source": "status_wallbox_connector_1"}
    flow = _options_flow(entry)
    process = AsyncMock(return_value=(None, {"url": "unreachable"}))
    monkeypatch.setattr(config_flow, "process_user_input", process)
    monkeypatch.setattr(config_flow, "get_wallbox_source_options",
                        AsyncMock(return_value={"auto": "Auto-detect (recommended)"}))
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value=None))
    await flow.async_step_init({"url": "http://192.168.1.50/deviceMessages", "interval": 60})
    assert process.call_args.kwargs["stored"] == entry.options


# ---------------------------------------------------------------------------
# Way out after "auto": go on without the Enpal API
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_menu_offers_fallback_only_after_auto():
    flow = _Flow("192.168.1.50")
    assert "api_psk_fallback" not in (await flow.async_step_api_psk())["menu_options"]
    flow._api_auto_selected = True
    assert (await flow.async_step_api_psk())["menu_options"] == [
        "api_psk_enrol", "api_psk_manual", "api_psk_fallback"]


@pytest.mark.asyncio
@pytest.mark.parametrize("websocket, expected", [(True, "websocket"), (False, "html")])
async def test_setup_fallback_creates_entry_without_api(session, monkeypatch, websocket, expected):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value="8.53.2"))
    monkeypatch.setattr(config_flow, "detect_websocket_support", AsyncMock(return_value=websocket))
    async with MockEnpalBox(psk=None) as box:
        flow = _config_flow()
        flow.hass.config.language = "de"
        flow._url = f"http://{box.host}/deviceMessages"
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        result = await flow.async_step_configure(
            {"interval": 60, "data_source": "auto"})
        assert "api_psk_fallback" in result["menu_options"]
        result = await flow.async_step_api_psk_fallback()
    assert result["type"] == "create_entry"
    assert result["options"]["data_source"] == expected
    assert "psk" not in result["data"]


@pytest.mark.asyncio
async def test_explicit_api_choice_has_no_fallback(session, monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: session)
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value="8.53.2"))
    async with MockEnpalBox(psk=None) as box:
        flow = _config_flow()
        flow.hass.config.language = "de"
        flow._url = f"http://{box.host}/deviceMessages"
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()
        result = await flow.async_step_configure(
            {"interval": 60, "data_source": "enpal_api"})
    assert result["menu_options"] == ["api_psk_enrol", "api_psk_manual"]


@pytest.mark.asyncio
async def test_options_fallback_keeps_other_options(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "detect_websocket_support", AsyncMock(return_value=True))
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {"use_options_flow": True}
    entry.options = {"url": "http://192.168.1.50/deviceMessages", "data_source": "html"}
    flow = _options_flow(entry)
    flow._pending_options = {"url": "http://192.168.1.50/deviceMessages",
                             "data_source": "enpal_api", "interval": 30}
    flow._api_auto_selected = True
    result = await flow.async_step_api_psk_fallback()
    assert result["type"] == "create_entry"
    assert result["data"] == {"url": "http://192.168.1.50/deviceMessages",
                              "data_source": "websocket", "interval": 30}


@pytest.mark.parametrize("lang", ["en", "de"])
def test_fallback_is_translated(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    for section in ("config", "options"):
        assert data[section]["step"]["api_psk"]["menu_options"]["api_psk_fallback"]


@pytest.mark.asyncio
async def test_websocket_probe_failure_is_debug_only(caplog):
    """Detection on a box without WebSocket must not log an error."""
    import logging

    from custom_components.enpal_webparser.config_flow import detect_websocket_support

    with caplog.at_level(logging.DEBUG):
        assert await detect_websocket_support(MagicMock(), "http://127.0.0.1:1") is False
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize("typed, expected", [
    ("192.168.2.70", "http://192.168.2.70/deviceMessages"),
    (" 192.168.2.70/ ", "http://192.168.2.70/deviceMessages"),
    ("enpal-box.local", "http://enpal-box.local/deviceMessages"),
    ("192.168.2.70:8080", "http://192.168.2.70:8080/deviceMessages"),
    ("http://192.168.2.70", "http://192.168.2.70/deviceMessages"),
    ("http://192.168.2.70/deviceMessages", "http://192.168.2.70/deviceMessages"),
])
def test_bare_ip_or_host_is_accepted(typed, expected):
    from custom_components.enpal_webparser.config_flow import sanitize_url

    assert sanitize_url(typed) == (expected, None)


@pytest.mark.parametrize("typed", ["", "ftp://192.168.2.70", "https://192.168.2.70",
                                   "http://", "192.168 2.70"])
def test_invalid_addresses_are_rejected(typed):
    from custom_components.enpal_webparser.config_flow import sanitize_url

    assert sanitize_url(typed)[1] == "invalid_format"


@pytest.mark.asyncio
async def test_box_probes_run_at_the_same_time(monkeypatch):
    """An unreachable address must not add up three timeouts (F2)."""
    from custom_components.enpal_webparser import config_flow
    from custom_components.enpal_webparser.api import enpal_api_client

    async def _slow_page(session, url, timeout=30):
        await asyncio.sleep(0.3)
        return None

    async def _slow_api(session, host, timeout=10):
        await asyncio.sleep(0.3)
        raise enpal_api_client.CannotConnect("down")

    monkeypatch.setattr(config_flow, "_fetch_html", _slow_page)
    monkeypatch.setattr(enpal_api_client, "psk_status", _slow_api)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    loop = asyncio.get_running_loop()
    start = loop.time()
    result = await config_flow.detect_box_interfaces(MagicMock(), "http://192.168.2.99/deviceMessages")
    assert result == (False, False)
    assert loop.time() - start < 0.6


def test_influx_token_is_masked_and_never_sent_to_the_form():
    """F10: the stored token is no default of the form field."""
    from homeassistant.helpers.selector import TextSelector

    from custom_components.enpal_webparser.config_flow import get_form_schema

    secret = "t0ken-that-must-not-leave"
    schema = get_form_schema({"url": "http://192.168.1.50/deviceMessages", "interval": 60,
                              "data_source": "influxdb",
                              "influx_token": secret})
    field = next(k for k in schema.schema if k == "influx_token")
    assert isinstance(schema.schema[field], TextSelector)
    assert schema.schema[field].config["type"] == "password"
    assert secret not in repr(field.default)


@pytest.mark.asyncio
async def test_empty_influx_token_keeps_the_stored_one(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    seen = {}

    async def _validate(hass, url, user_input):
        seen["token"] = user_input["influx_token"]
        return None

    monkeypatch.setattr(config_flow, "validate_enpal_url", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "validate_influx_settings", _validate)
    result, errors = await config_flow.process_user_input(
        MagicMock(), {"url": "http://192.168.1.50/deviceMessages", "interval": 60,
                      "data_source": "influxdb", "influx_token": ""},
        stored={"influx_token": "stored-token"})
    assert errors == {}
    assert seen["token"] == "stored-token"
    assert result["influx_token"] == "stored-token"


@pytest.mark.parametrize("stored, shown", [
    ("http://192.168.2.70/deviceMessages", "192.168.2.70"),
    ("http://192.168.2.70:8080/deviceMessages", "192.168.2.70:8080"),
    ("http://enpal.local/proxy/deviceMessages", "http://enpal.local/proxy/deviceMessages"),
])
def test_forms_show_the_plain_address(stored, shown):
    from custom_components.enpal_webparser.config_flow import display_address, sanitize_url

    assert display_address(stored) == shown
    assert sanitize_url(shown) == (stored, None)


@pytest.mark.asyncio
async def test_manual_step_has_no_prefilled_url():
    flow = _config_flow()
    result = await flow.async_step_manual()
    field = next(iter(result["data_schema"].schema))
    assert str(field) == "url"
    import voluptuous as vol

    assert field.default is vol.UNDEFINED


@pytest.mark.asyncio
async def test_configure_step_shows_the_plain_address(monkeypatch):
    from custom_components.enpal_webparser import config_flow

    monkeypatch.setattr(config_flow, "detect_box_interfaces", AsyncMock(return_value=(True, False)))
    monkeypatch.setattr(config_flow, "get_firmware_version", AsyncMock(return_value="8.53.2"))
    flow = _config_flow()
    flow.hass.config.language = "de"
    result = await flow.async_step_configure({"url": "192.168.1.50"})
    assert result["step_id"] == "configure"
    assert result["description_placeholders"]["url"] == "192.168.1.50"


@pytest.mark.parametrize("typed", ["fd00::20e:c6ff:fe06:14d3", "fd00::1/", "::1"])
def test_bare_ipv6_is_rejected(typed):
    """Issue #221: urlparse read "fd00" as host of http://fd00::.../."""
    from custom_components.enpal_webparser.config_flow import sanitize_url

    assert sanitize_url(typed)[1] == "ipv6_without_brackets"


@pytest.mark.parametrize("typed, expected", [
    ("http://[fd00::20e:c6ff:fe06:14d3]/deviceMessages",
     "http://[fd00::20e:c6ff:fe06:14d3]/deviceMessages"),
    ("[fd00::1]", "http://[fd00::1]/deviceMessages"),
])
def test_ipv6_in_brackets_stays_accepted(typed, expected):
    from custom_components.enpal_webparser.config_flow import display_address, sanitize_url

    assert sanitize_url(typed) == (expected, None)
    # The options show the stored address; saving it again keeps it.
    assert sanitize_url(display_address(expected)) == (expected, None)


@pytest.mark.parametrize("url", ["http://fd00::20e:c6ff:fe06:14d3/deviceMessages",
                                 "http://192.168.1.50:abc/deviceMessages"])
def test_url_with_unreadable_port_is_invalid(url):
    from custom_components.enpal_webparser.config_flow import is_valid_enpal_url_format

    assert is_valid_enpal_url_format(url) is False


@pytest.mark.parametrize("lang", ["en", "de"])
def test_ipv6_error_is_translated(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    for section in ("config", "options"):
        assert "[" in data[section]["error"]["ipv6_without_brackets"]
