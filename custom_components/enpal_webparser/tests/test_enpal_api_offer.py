"""Repair issue that offers the switch to the Enpal API.

The box is asked over its PSK status endpoint; the repair flow sets up the
key with the shared PSK steps and switches the data source.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import aiohttp
import pytest
import pytest_asyncio

from custom_components.enpal_webparser import enpal_api_flow, enpal_api_offer, repairs
from custom_components.enpal_webparser.api.enpal_api_client import (
    ApiNotSupported,
    CannotConnect,
    ProtocolError,
)
from custom_components.enpal_webparser.const import DATA_SOURCE_ENPAL_API, DOMAIN
from custom_components.enpal_webparser.enpal_api_offer import (
    CHECK_INTERVAL,
    async_check_data_source_hints,
    async_check_enpal_api,
    async_check_legacy_wallbox_addon,
    async_start_enpal_api_check,
    enpal_api_issue_id,
    legacy_addon_issue_id,
)
from custom_components.enpal_webparser.repairs import (
    EnpalApiAvailableRepairFlow,
    HtmlModeUnsupportedRepairFlow,
    WallboxStatusSourceRepairFlow,
    async_create_fix_flow,
)

from .enpal_api_mock import MockEnpalBox
from .test_enpal_api_flow import window_check

PSK = bytes(range(32))
TRANSLATIONS = Path(__file__).parent.parent / "translations"


def _entry(data_source="websocket", host="192.168.1.50", data=None):
    return SimpleNamespace(
        entry_id="e1",
        data=dict(data or {}),
        options={"url": f"http://{host}/deviceMessages", "data_source": data_source,
                 "use_wallbox": True, "interval": 60},
        async_on_unload=Mock(),
        async_create_background_task=Mock(side_effect=lambda hass, coro, name: coro.close()),
    )


@pytest.fixture
def issues(monkeypatch):
    calls = SimpleNamespace(created=[], deleted=[])
    monkeypatch.setattr(enpal_api_offer.ir, "async_create_issue",
                        lambda hass, domain, issue_id, **kw: calls.created.append((issue_id, kw)))
    monkeypatch.setattr(enpal_api_offer.ir, "async_delete_issue",
                        lambda hass, domain, issue_id: calls.deleted.append(issue_id))
    return calls


@pytest_asyncio.fixture
async def session(monkeypatch):
    async with aiohttp.ClientSession() as client_session:
        monkeypatch.setattr(enpal_api_offer, "async_get_clientsession", lambda hass: client_session)
        monkeypatch.setattr(enpal_api_flow, "async_get_clientsession", lambda hass: client_session)
        yield client_session


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("data_source", ["websocket", "html", "influxdb"])
async def test_box_with_api_raises_issue(session, issues, data_source):
    async with MockEnpalBox(psk=None) as box:
        await async_check_enpal_api(MagicMock(), _entry(data_source, box.host))
    assert issues.deleted == []
    [(issue_id, kw)] = issues.created
    assert issue_id == enpal_api_issue_id("e1")
    assert kw["is_fixable"] is True
    assert kw["severity"] == enpal_api_offer.ir.IssueSeverity.WARNING
    assert kw["translation_key"] == "enpal_api_available"
    assert kw["translation_placeholders"] == {"firmware_version": "9.1.0"}
    assert kw["data"] == {"entry_id": "e1", "firmware_version": "9.1.0"}


@pytest.mark.asyncio
async def test_first_draft_box_raises_issue_without_version(session, issues):
    async with MockEnpalBox(psk=PSK, legacy=True) as box:
        await async_check_enpal_api(MagicMock(), _entry("websocket", box.host))
    [(_, kw)] = issues.created
    assert kw["translation_placeholders"] == {"firmware_version": "?"}


@pytest.mark.asyncio
async def test_entry_without_data_source_counts_as_html(session, issues):
    entry = _entry()
    async with MockEnpalBox() as box:
        entry.options = {"url": f"http://{box.host}/deviceMessages"}
        await async_check_enpal_api(MagicMock(), entry)
    assert len(issues.created) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ApiNotSupported(), ProtocolError()])
async def test_box_without_api_clears_issue(monkeypatch, issues, error):
    monkeypatch.setattr(enpal_api_offer, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(enpal_api_offer, "psk_status", AsyncMock(side_effect=error))
    await async_check_enpal_api(MagicMock(), _entry())
    assert issues.created == []
    assert issues.deleted == [enpal_api_issue_id("e1")]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [CannotConnect(), RuntimeError("boom")])
async def test_unreachable_box_leaves_issue_alone(monkeypatch, issues, error):
    monkeypatch.setattr(enpal_api_offer, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(enpal_api_offer, "psk_status", AsyncMock(side_effect=error))
    await async_check_enpal_api(MagicMock(), _entry())
    assert issues.created == [] and issues.deleted == []


@pytest.mark.asyncio
async def test_unreachable_box_over_the_network(session, issues):
    # Nothing listens on this port.
    await async_check_enpal_api(MagicMock(), _entry(host="127.0.0.1:9"))
    assert issues.created == [] and issues.deleted == []


@pytest.mark.asyncio
async def test_enpal_api_entry_only_clears_issue(monkeypatch, issues):
    status = AsyncMock()
    monkeypatch.setattr(enpal_api_offer, "psk_status", status)
    await async_check_enpal_api(MagicMock(), _entry(DATA_SOURCE_ENPAL_API))
    status.assert_not_called()
    assert issues.deleted == [enpal_api_issue_id("e1")]


def test_start_checks_now_and_periodically(monkeypatch, issues):
    tracked = []
    monkeypatch.setattr(enpal_api_offer, "async_track_time_interval",
                        lambda hass, action, interval: tracked.append(interval) or "unsub")
    entry = _entry()
    async_start_enpal_api_check(MagicMock(), entry)
    entry.async_create_background_task.assert_called_once()
    assert tracked == [CHECK_INTERVAL]
    entry.async_on_unload.assert_called_once_with("unsub")


def test_start_in_enpal_api_mode_checks_too(monkeypatch, issues):
    # In Enpal API mode the add-on hint is checked the same way.
    tracked = []
    monkeypatch.setattr(enpal_api_offer, "async_track_time_interval",
                        lambda hass, action, interval: tracked.append(interval) or "unsub")
    entry = _entry(DATA_SOURCE_ENPAL_API)
    async_start_enpal_api_check(MagicMock(), entry)
    entry.async_create_background_task.assert_called_once()
    assert tracked == [CHECK_INTERVAL]


# ---------------------------------------------------------------------------
# Legacy wallbox add-on: not used with any data source any more
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def addon(monkeypatch, session):
    """Local stand-in for the legacy add-on; .status sets its answer."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    state = SimpleNamespace(status=200)

    async def _status(request):
        return web.json_response({"success": True}, status=state.status)

    app = web.Application()
    app.router.add_get("/wallbox/status", _status)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(enpal_api_offer, "LEGACY_ADDON_ENDPOINT",
                        f"http://{server.host}:{server.port}/wallbox")
    yield state
    await server.close()


@pytest.mark.asyncio
async def test_running_addon_in_api_mode_raises_issue(addon, issues):
    await async_check_legacy_wallbox_addon(MagicMock(), _entry(DATA_SOURCE_ENPAL_API))
    [(issue_id, kw)] = issues.created
    assert issue_id == legacy_addon_issue_id("e1")
    assert kw["is_fixable"] is False
    assert kw["severity"] == enpal_api_offer.ir.IssueSeverity.WARNING
    assert kw["translation_key"] == "legacy_wallbox_addon"


@pytest.mark.asyncio
async def test_addon_answering_with_error_counts_as_gone(addon, issues):
    addon.status = 500
    await async_check_legacy_wallbox_addon(MagicMock(), _entry(DATA_SOURCE_ENPAL_API))
    assert issues.created == []
    assert issues.deleted == [legacy_addon_issue_id("e1")]


@pytest.mark.asyncio
async def test_uninstalled_addon_clears_issue(monkeypatch, session, issues):
    monkeypatch.setattr(enpal_api_offer, "LEGACY_ADDON_ENDPOINT", "http://127.0.0.1:1/wallbox")
    await async_check_legacy_wallbox_addon(MagicMock(), _entry(DATA_SOURCE_ENPAL_API))
    assert issues.created == []
    assert issues.deleted == [legacy_addon_issue_id("e1")]


@pytest.mark.asyncio
@pytest.mark.parametrize("data_source", ["websocket", "html", "influxdb"])
async def test_running_addon_raises_issue_with_every_source(addon, issues, data_source):
    await async_check_legacy_wallbox_addon(MagicMock(), _entry(data_source))
    assert [i for i, _ in issues.created] == [legacy_addon_issue_id("e1")]
    assert issues.deleted == []


@pytest.mark.asyncio
async def test_hints_in_api_mode(addon, issues):
    """Enpal API mode: no offer, but the add-on hint."""
    await async_check_data_source_hints(MagicMock(), _entry(DATA_SOURCE_ENPAL_API))
    assert issues.deleted == [enpal_api_issue_id("e1")]
    assert [i for i, _ in issues.created] == [legacy_addon_issue_id("e1")]


@pytest.mark.parametrize("lang", ["en", "de"])
def test_addon_issue_is_translated(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    issue = data["issues"]["legacy_wallbox_addon"]
    assert issue["title"] and issue["description"]
    assert "fix_flow" not in issue


# ---------------------------------------------------------------------------
# Repair flow
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fix_flow_dispatch():
    data = {"entry_id": "e1", "firmware_version": "9.1.0"}
    flow = await async_create_fix_flow(MagicMock(), enpal_api_issue_id("e1"), data)
    assert isinstance(flow, EnpalApiAvailableRepairFlow)
    assert flow._firmware_version == "9.1.0"
    flow = await async_create_fix_flow(MagicMock(), "html_mode_unsupported_firmware_e1", data)
    assert isinstance(flow, HtmlModeUnsupportedRepairFlow)
    flow = await async_create_fix_flow(MagicMock(), "wallbox_status_source_missing_e1", data)
    assert isinstance(flow, WallboxStatusSourceRepairFlow)


def _flow(entry):
    flow = EnpalApiAvailableRepairFlow(entry.entry_id if entry else "gone", "9.1.0")
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry = Mock(return_value=entry)
    flow.hass.async_create_task = lambda coro, *args, **kwargs: asyncio.create_task(coro)
    return flow


def _update(flow):
    flow.hass.config_entries.async_update_entry.assert_called_once()
    return flow.hass.config_entries.async_update_entry.call_args.kwargs


@pytest.mark.asyncio
async def test_flow_explains_first():
    result = await _flow(_entry()).async_step_init()
    assert result["type"] == "form" and result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"firmware_version": "9.1.0"}


def _registry(monkeypatch, flow, entities):
    """Registry entries (unique_id, entity_id, state) of the entry."""
    reg = [SimpleNamespace(unique_id=u, entity_id=e) for u, e, _ in entities]
    states = {e: SimpleNamespace(state=st) for _, e, st in entities if st is not None}
    monkeypatch.setattr(repairs.er, "async_get", lambda hass: None)
    monkeypatch.setattr(repairs.er, "async_entries_for_config_entry", lambda r, eid: reg)
    flow.hass.states.get = states.get


@pytest.mark.asyncio
async def test_flow_lists_battery_counters_that_get_new_ids(monkeypatch):
    flow = _flow(_entry())
    _registry(monkeypatch, flow, [
        ("inverter_energy_battery_charge_lifetime", "sensor.inverter_energy_battery_charge_lifetime", "8476.15"),
        ("inverter_energy_battery_discharge_lifetime", "sensor.wr_discharge", "8274.44"),
        ("inverter_power_dc_total", "sensor.inverter_power_dc_total", "63"),
    ])
    result = await flow.async_step_init()
    assert result["step_id"] == "confirm_new_ids"
    assert result["description_placeholders"]["entities"] == (
        "- `sensor.inverter_energy_battery_charge_lifetime`\n- `sensor.wr_discharge`")
    # Confirming continues like the plain confirm step
    result = await flow.async_step_confirm_new_ids({})
    assert result["type"] == "menu" and result["step_id"] == "api_psk"


@pytest.mark.asyncio
async def test_flow_ignores_left_over_battery_entities(monkeypatch):
    # Unavailable (e.g. from an earlier data source) or without state: no hint
    flow = _flow(_entry())
    _registry(monkeypatch, flow, [
        ("inverter_energy_battery_charge_lifetime", "sensor.a", "unavailable"),
        ("inverter_energy_battery_discharge_lifetime", "sensor.b", None),
    ])
    result = await flow.async_step_init()
    assert result["step_id"] == "confirm"


@pytest.mark.parametrize("lang", ["en", "de"])
def test_new_ids_step_is_translated(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    step = data["issues"]["enpal_api_available"]["fix_flow"]["step"]["confirm_new_ids"]
    assert "{entities}" in step["description"] and "{firmware_version}" in step["description"]


@pytest.mark.asyncio
async def test_flow_without_entry_aborts():
    result = await _flow(None).async_step_confirm()
    assert result["type"] == "abort" and result["reason"] == "entry_not_found"


@pytest.mark.asyncio
async def test_flow_without_stored_key_offers_key_setup():
    flow = _flow(_entry(host="192.168.1.50"))
    result = await flow.async_step_confirm({})
    assert result["type"] == "menu" and result["step_id"] == "api_psk"
    assert result["menu_options"] == ["api_psk_enrol", "api_psk_manual"]
    assert flow._api_host == "192.168.1.50"
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_new_key_switches_in_one_update_and_is_shown():
    entry = _entry(data={"use_options_flow": True})
    flow = _flow(entry)
    result = await flow._async_api_psk_done("ab" * 32, new_key=True)
    update = _update(flow)
    assert update["data"] == {"use_options_flow": True, "psk": "ab" * 32}
    assert update["options"]["data_source"] == DATA_SOURCE_ENPAL_API
    # Everything else stays as it was.
    assert {k: v for k, v in update["options"].items() if k != "data_source"} == {
        k: v for k, v in entry.options.items() if k != "data_source"}
    # Reloaded once, already in Enpal API mode (there is no update listener).
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")
    assert result["step_id"] == "api_psk_show"
    assert result["description_placeholders"] == {"psk": "ab" * 32}

    result = await flow.async_step_api_psk_show({})
    assert result["type"] == "create_entry"
    assert flow._api_shown_psk is None


@pytest.mark.asyncio
async def test_existing_key_switches_without_showing_it():
    flow = _flow(_entry())
    result = await flow._async_api_psk_done("cd" * 32, new_key=False)
    assert _update(flow)["data"]["psk"] == "cd" * 32
    assert result["type"] == "create_entry"


@pytest.mark.asyncio
async def test_existing_key_reloads_the_entry_once():
    flow = _flow(_entry())
    await flow._async_api_psk_done("cd" * 32, new_key=False)
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_manual_key_through_the_flow(session):
    async with MockEnpalBox(psk=PSK) as box:
        flow = _flow(_entry(host=box.host))
        await flow.async_step_confirm({})
        result = await flow.async_step_api_psk_manual({"api_psk": PSK.hex()})
    assert result["type"] == "create_entry"
    assert _update(flow)["data"]["psk"] == PSK.hex()


@pytest.mark.asyncio
async def test_enrolment_through_the_flow(session):
    async with MockEnpalBox(psk=None, enrol_window=300) as box:
        flow = _flow(_entry(host=box.host))
        await flow.async_step_confirm({})
        # The real FlowHandler builds the progress results here.
        result = await window_check(flow)
        assert result["step_id"] == "api_psk_enrol_confirm"
        result = await flow.async_step_api_psk_enrol_confirm({})
        assert result["step_id"] == "api_psk_show"
        assert _update(flow)["data"]["psk"] == box.psk.hex()


@pytest.mark.asyncio
async def test_stored_valid_key_switches_directly(session):
    async with MockEnpalBox(psk=PSK) as box:
        flow = _flow(_entry(host=box.host, data={"psk": PSK.hex()}))
        result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    assert _update(flow)["options"]["data_source"] == DATA_SOURCE_ENPAL_API


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [bytes(32).hex(), "not-a-key"])
async def test_stored_unusable_key_leads_to_key_setup(session, stored):
    async with MockEnpalBox(psk=PSK) as box:
        flow = _flow(_entry(host=box.host, data={"psk": stored}))
        result = await flow.async_step_confirm({})
    assert result["type"] == "menu" and result["step_id"] == "api_psk"
    flow.hass.config_entries.async_update_entry.assert_not_called()


# ---------------------------------------------------------------------------
# Translations: repair flows read their texts from issues.<key>.fix_flow
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lang", ["en", "de"])
def test_translations_cover_the_repair_flow(lang):
    data = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))
    issue = data["issues"]["enpal_api_available"]
    assert "{firmware_version}" in issue["title"]
    flow = issue["fix_flow"]
    assert "{firmware_version}" in flow["step"]["confirm"]["description"]
    for step in ("confirm", "api_psk", "api_psk_enrol", "api_psk_enrol_confirm",
                 "api_psk_manual", "api_psk_show"):
        assert flow["step"][step]["title"], step
    assert set(flow["step"]["api_psk"]["menu_options"]) == {"api_psk_enrol", "api_psk_manual"}
    assert flow["step"]["api_psk_manual"]["data"]["api_psk"]
    assert "{psk}" in flow["step"]["api_psk_show"]["description"]
    errors = {enpal_api_flow.error_key(err) for err in (
        ApiNotSupported(), CannotConnect(), ProtocolError(),
        enpal_api_flow.PskNotConfigured(), enpal_api_flow.PskAuthFailed(),
        enpal_api_flow.EnrolmentClosed(), enpal_api_flow.SessionLimitReached())}
    for error in errors | {"invalid_psk_format"}:
        assert flow["error"][error], error
    assert flow["abort"]["entry_not_found"]


def test_issue_id_is_per_entry():
    assert enpal_api_issue_id("abc") == "enpal_api_available_abc"
    assert DOMAIN == "enpal_webparser"
    assert repairs.ENPAL_API_ISSUE_PREFIX == "enpal_api_available"
