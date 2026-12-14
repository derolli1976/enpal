#
# Tests for Enpal Webparser - coordinator.py (data client factory)
#

from types import SimpleNamespace

import pytest

from custom_components.enpal_webparser import coordinator as coordinator_module
from custom_components.enpal_webparser.api import (
    EnpalHtmlClient,
    EnpalInfluxClient,
    EnpalWebSocketClient,
)
from custom_components.enpal_webparser.runtime import EnpalRuntimeData

SHARED_SESSION = object()


def _entry(data_source, api_client=None, **options):
    return SimpleNamespace(
        entry_id="e1",
        options={"url": "http://192.168.1.50/deviceMessages", "data_source": data_source, **options},
        runtime_data=EnpalRuntimeData(platforms=["sensor"], api_client=api_client),
    )


@pytest.fixture(autouse=True)
def shared_session(monkeypatch):
    monkeypatch.setattr(coordinator_module, "async_get_clientsession", lambda hass: SHARED_SESSION)


def test_html_and_influx_clients_get_the_shared_session():
    html = coordinator_module.create_data_client(None, _entry("html"))
    assert isinstance(html, EnpalHtmlClient)
    assert html.base_url == "http://192.168.1.50"
    assert html._shared_session is SHARED_SESSION

    influx = coordinator_module.create_data_client(
        None, _entry("influxdb", influx_token="t", influx_org="enpal")
    )
    assert isinstance(influx, EnpalInfluxClient)
    assert influx._shared_session is SHARED_SESSION


def test_websocket_client_for_the_websocket_mode():
    client = coordinator_module.create_data_client(None, _entry("websocket"))
    assert isinstance(client, EnpalWebSocketClient)
    assert client.base_url == "http://192.168.1.50"


def test_enpal_api_reuses_the_client_started_by_the_setup():
    started = object()
    assert coordinator_module.create_data_client(None, _entry("enpal_api", started)) is started
