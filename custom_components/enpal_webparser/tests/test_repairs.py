#
# Tests for Enpal Webparser - repair flows
#
# The entry has no update listener (the options flow reloads through
# OptionsFlowWithReload), so a repair flow that changes the options must
# reload the entry itself.
#
# To run: pytest custom_components/enpal_webparser/tests/test_repairs.py
#

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.enpal_webparser.repairs import (
    HtmlModeUnsupportedRepairFlow,
    WallboxStatusSourceRepairFlow,
)


def _with_entry(flow):
    entry = SimpleNamespace(
        entry_id="e1",
        options={"url": "http://192.168.1.50/deviceMessages", "data_source": "html",
                 "use_wallbox": True, "interval": 60},
    )
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry.return_value = entry
    return flow


def _new_options(flow) -> dict:
    return flow.hass.config_entries.async_update_entry.call_args.kwargs["options"]


@pytest.mark.asyncio
async def test_wallbox_status_source_repair_reloads_the_entry():
    flow = _with_entry(WallboxStatusSourceRepairFlow("e1"))
    result = await flow.async_step_select(
        {"wallbox_status_source": "status_wallbox_connector_1"})
    assert result["type"] == "create_entry"
    assert _new_options(flow)["wallbox_status_source"] == "status_wallbox_connector_1"
    assert _new_options(flow)["data_source"] == "html"
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
async def test_html_mode_repair_switches_to_websocket_and_reloads():
    flow = _with_entry(HtmlModeUnsupportedRepairFlow("e1", "8.51.0"))
    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    assert _new_options(flow)["data_source"] == "websocket"
    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("e1")


@pytest.mark.asyncio
@pytest.mark.parametrize("flow", [
    WallboxStatusSourceRepairFlow("gone"),
    HtmlModeUnsupportedRepairFlow("gone", "8.51.0"),
])
async def test_repair_of_a_removed_entry_aborts(flow):
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda entry_id: None))
    step = (flow.async_step_select if isinstance(flow, WallboxStatusSourceRepairFlow)
            else flow.async_step_confirm)
    result = await step({})
    assert result["type"] == "abort" and result["reason"] == "entry_not_found"
