#
# Tests for Enpal Webparser - Enpal API client (api/enpal_api_client.py)
#
# Runs the client against the in-process mock box (enpal_api_mock.py):
# PSK status and enrolment, encrypted session, snapshot and stream, split
# responses, request timeouts, reconnect, wallbox errors, PSK renewal and
# the rate limit.
#
# To run: pytest custom_components/enpal_webparser/tests/test_enpal_api_client.py
#

import asyncio
import contextlib
import os
import time

import aiohttp
import pytest

from custom_components.enpal_webparser.api.enpal_api_client import (
    ApiNotSupported,
    CannotConnect,
    EnpalLocalApiClient,
    EnrolmentClosed,
    PskAuthFailed,
    PskNotConfigured,
    RateLimiter,
    RequestFailed,
    RequestTimeout,
    WallboxError,
    enrol,
    host_from_url,
    is_psk_status_answer,
    open_session,
    parse_psk,
    psk_status,
)
from custom_components.enpal_webparser.utils import make_id

from .enpal_api_mock import MockEnpalBox, make_value

PSK = bytes(range(32))

BASE_VALUES = [
    make_value("Power.DC.Total", 3120, "W", "inverter"),
    make_value("Energy.Battery.Charge.Level", 64, "Percent", "battery"),
    make_value("Energy.Grid.Import.Lifetime", 4711.5, "kWh", "inverter"),
    make_value("Status.Wallbox.Connector.1", "Available", device_type="wallbox"),
    make_value("Mode.Charge.Connector.1", "Solar", device_type="wallbox"),
    make_value("Power.Grid.Export", 0, "W", "inverter", status="missing"),
]


@contextlib.asynccontextmanager
async def _box_and_client(values=None, psk=PSK, client_psk=None, **client_kwargs):
    box = MockEnpalBox(values=list(values if values is not None else BASE_VALUES),
                       psk=psk, chunk_size=client_kwargs.pop("chunk_size", 2),
                       rate_limit=client_kwargs.pop("box_rate_limit", 100))
    await box.start()
    session = aiohttp.ClientSession()
    options = dict(settle_time=0.05, snapshot_timeout=2, connect_wait=5,
                   backoff=(0.05,), handshake_timeout=2, request_timeout=1,
                   rate_limiter=RateLimiter(100, 1.0), heartbeat=None)
    options.update(client_kwargs)
    client = EnpalLocalApiClient(session, box.url, client_psk or PSK, **options)
    try:
        yield box, client
    finally:
        await client.close()
        await session.close()
        await box.close()


async def _wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.02)
    return predicate()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url, host", [
    ("http://192.168.1.50/deviceMessages", "192.168.1.50"),
    ("192.168.1.50", "192.168.1.50"),
    ("http://enpal.local:8080/", "enpal.local:8080"),
    ("http://[fd00::12]/deviceMessages", "[fd00::12]"),
])
def test_host_from_url(url, host):
    assert host_from_url(url) == host


def test_parse_psk():
    assert parse_psk("AB" * 32) == bytes([0xAB]) * 32
    assert parse_psk("  " + "0f" * 32 + "\n") == bytes([0x0F]) * 32
    for bad in ("", "ab" * 31, "zz" * 32, "ab" * 33):
        with pytest.raises(ValueError):
            parse_psk(bad)


def test_is_psk_status_answer():
    assert is_psk_status_answer("0")
    assert is_psk_status_answer(" 540\n")
    assert not is_psk_status_answer("<html>")
    assert not is_psk_status_answer("-1")
    assert not is_psk_status_answer("99999")


@pytest.mark.asyncio
async def test_rate_limiter_spreads_calls():
    limiter = RateLimiter(4, 0.2)
    start = time.monotonic()
    for _ in range(9):
        await limiter.acquire()
    # 9 calls with 4 per 0.2 s need at least two full periods.
    assert time.monotonic() - start >= 0.39


# ---------------------------------------------------------------------------
# PSK setup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_psk_status_and_enrolment():
    async with MockEnpalBox(psk=None, enrol_window=540) as box, aiohttp.ClientSession() as session:
        assert await psk_status(session, box.host) == 540
        psk = await enrol(session, box.host)
        assert len(psk) == 32
        assert psk == box.psk
        # The window closes after one enrolment.
        assert await psk_status(session, box.host) == 0
        with pytest.raises(EnrolmentClosed):
            await enrol(session, box.host)


@pytest.mark.asyncio
async def test_each_enrolment_creates_a_new_psk():
    async with MockEnpalBox(psk=PSK, enrol_window=300) as box, aiohttp.ClientSession() as session:
        new_psk = await enrol(session, box.host)
        assert new_psk != PSK
        with pytest.raises(PskAuthFailed):
            await open_session(session, box.host, PSK, timeout=2)
        channel = await open_session(session, box.host, new_psk, timeout=2)
        await channel.close()


@pytest.mark.asyncio
async def test_psk_status_errors():
    async with aiohttp.ClientSession() as session:
        with pytest.raises(CannotConnect):
            await psk_status(session, "127.0.0.1:1", timeout=2)

    async def _not_found(request):
        return aiohttp.web.Response(status=404)

    app = aiohttp.web.Application()
    app.router.add_get("/api/psk/status", _not_found)
    server = aiohttp.test_utils.TestServer(app)
    await server.start_server()
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ApiNotSupported):
                await psk_status(session, f"{server.host}:{server.port}")
    finally:
        await server.close()


# ---------------------------------------------------------------------------
# Handshake and error classes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_psk_configured_is_404():
    async with MockEnpalBox(psk=None) as box, aiohttp.ClientSession() as session:
        with pytest.raises(PskNotConfigured):
            await open_session(session, box.host, PSK, timeout=2)


@pytest.mark.asyncio
async def test_wrong_psk_is_auth_failure():
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        with pytest.raises(PskAuthFailed):
            await open_session(session, box.host, os.urandom(32), timeout=2)


@pytest.mark.asyncio
async def test_unreachable_box():
    async with aiohttp.ClientSession() as session:
        with pytest.raises(CannotConnect):
            await open_session(session, "127.0.0.1:1", PSK, timeout=2)


@pytest.mark.asyncio
async def test_client_counts_auth_failures_and_keeps_retrying():
    async with _box_and_client(client_psk=os.urandom(32), connect_wait=1) as (box, client):
        assert await client.connect() is False
        assert isinstance(client.last_error, PskAuthFailed)
        assert await _wait_for(lambda: client.auth_failures >= 3)
        assert not client.is_connected()


@pytest.mark.asyncio
async def test_client_reports_missing_psk_setup():
    async with _box_and_client(psk=None, connect_wait=1) as (box, client):
        assert await client.connect() is False
        assert isinstance(client.last_error, PskNotConfigured)
        assert client.auth_failures >= 1


# ---------------------------------------------------------------------------
# Snapshot and stream
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_snapshot_split_over_messages_is_complete():
    async with _box_and_client() as (box, client):
        assert await client.connect() is True
        result = await client.fetch_data()
        ids = {make_id(s["name"]): s for s in result["sensors"]}
        assert result["source"] == "enpal_api"
        assert ids["inverter_power_dc_total"]["value"] == 3120
        assert ids["energy_battery_charge_level"]["unit"] == "%"
        assert ids["status_wallbox_connector_1"]["value"] == "Available"
        # A value that has never been available creates no entity.
        assert "inverter_power_grid_export" not in ids
        assert box.received[0] == {"type": "startValueStream"}


@pytest.mark.asyncio
async def test_stream_updates_are_pushed():
    pushed = []

    async def _callback(result):
        pushed.append(result)

    async with _box_and_client() as (box, client):
        client.set_data_callback(_callback)
        assert await client.connect() is True
        pushed.clear()
        await box.push([make_value("Power.DC.Total", 2500.5, "W", "inverter")])
        assert await _wait_for(lambda: pushed)
        ids = {make_id(s["name"]): s for s in pushed[-1]["sensors"]}
        assert ids["inverter_power_dc_total"]["value"] == 2500.5


@pytest.mark.asyncio
async def test_missing_value_becomes_unavailable_not_zero():
    pushed = []

    async def _callback(result):
        pushed.append(result)

    async with _box_and_client() as (box, client):
        client.set_data_callback(_callback)
        await client.connect()
        pushed.clear()
        await box.push([make_value("Energy.Grid.Import.Lifetime", None, device_type="inverter",
                                   status="missing")])
        assert await _wait_for(lambda: pushed)
        sensor = {make_id(s["name"]): s for s in pushed[-1]["sensors"]}[
            "inverter_energy_grid_import_lifetime"]
        assert sensor["available"] is False
        assert sensor["value"] is None
        assert client.status_counts()["missing"] == 2


@pytest.mark.asyncio
async def test_unknown_message_types_and_fields_are_ignored():
    async with _box_and_client() as (box, client):
        await client.connect()
        for session in box.sessions:
            await session.send({"type": "somethingNew", "foo": 1})
            await session.send({"type": "values", "values": [
                {**make_value("Power.DC.Total", 1, "W", "inverter"), "extra": [1, 2]}]})
        assert await _wait_for(lambda: client.raw_value("Power.DC.Total")["value"] == 1)
        assert client.is_connected()


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_key_list_is_joined_and_reported():
    reported = []

    async def _on_keys(keys):
        reported.append(keys)

    async with _box_and_client(on_keys=_on_keys) as (box, client):
        await client.connect()
        assert await _wait_for(lambda: reported)
        assert {k["key"] for k in reported[0]} == {v["key"] for v in BASE_VALUES}
        assert client.known_keys == reported[0]


@pytest.mark.asyncio
async def test_values_request_split_and_unknown_key():
    async with _box_and_client() as (box, client):
        await client.connect()
        results = await client.get_values(["Power.DC.Total", "Energy.Battery.Charge.Level",
                                           "No.Such.Key"])
        assert [r["key"] for r in results] == ["Power.DC.Total", "Energy.Battery.Charge.Level",
                                              "No.Such.Key"]
        assert results[2]["status"] == "unknown"


@pytest.mark.asyncio
async def test_values_request_with_dash_key_is_rejected():
    async with _box_and_client() as (box, client):
        await client.connect()
        with pytest.raises(RequestFailed) as err:
            await client.get_values(["Power.DC.Total", "LTE.Fail-over.Message.0"])
        assert err.value.code == "invalidMessage"


@pytest.mark.asyncio
async def test_request_timeout_cleans_up():
    async with _box_and_client(request_timeout=0.3) as (box, client):
        await client.connect()
        box.ignore_types.add("chargeModeRequest")
        with pytest.raises(RequestTimeout):
            await client.get_charge_mode()
        assert client._pending == {}
        # The session is still usable afterwards.
        box.ignore_types.clear()
        assert await client.get_charge_mode() == "solar"


@pytest.mark.asyncio
async def test_request_without_connection():
    async with _box_and_client() as (box, client):
        with pytest.raises(CannotConnect):
            await client.get_charge_mode()


# ---------------------------------------------------------------------------
# Reconnect
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reconnect_after_drop_fails_pending_requests():
    async with _box_and_client(request_timeout=5) as (box, client):
        await client.connect()
        box.ignore_types.add("chargeModeRequest")
        request = asyncio.create_task(client.get_charge_mode())
        await asyncio.sleep(0.1)
        await box.drop_sessions()
        with pytest.raises(CannotConnect):
            await request
        assert await _wait_for(lambda: client.is_connected() and box.session_count == 2)
        assert client.connections == 2
        assert client.auth_failures == 0


@pytest.mark.asyncio
async def test_data_survives_reconnect():
    async with _box_and_client() as (box, client):
        await client.connect()
        await box.drop_sessions()
        assert await _wait_for(lambda: not client.is_connected(), timeout=1)
        # Last known values stay available for the coordinator fallback.
        assert client.sensors()
        assert await _wait_for(client.is_connected)


# ---------------------------------------------------------------------------
# Wallbox
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_wallbox_requests():
    async with _box_and_client() as (box, client):
        await client.connect()
        assert await client.get_charge_mode() == "solar"
        await client.set_charge_mode("fast")
        assert box.charge_mode == "fast"
        assert await _wait_for(
            lambda: client.raw_value("Mode.Charge.Connector.1")["value"] == "Fast")
        await client.start_charging()
        assert await _wait_for(
            lambda: client.raw_value("Status.Wallbox.Connector.1")["value"] == "Charging")
        await client.stop_charging()
        with pytest.raises(ValueError):
            await client.set_charge_mode("full")


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["unavailable", "failed"])
async def test_wallbox_errors(code):
    async with _box_and_client() as (box, client):
        await client.connect()
        box.wallbox_error = {"code": code, "message": "Mock wallbox error."}
        for call in (client.get_charge_mode, client.start_charging, client.stop_charging,
                     lambda: client.set_charge_mode("eco")):
            with pytest.raises(WallboxError) as err:
                await call()
            assert err.value.code == code


# ---------------------------------------------------------------------------
# PSK renewal
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_renew_psk_reconnects_with_new_key():
    async with _box_and_client() as (box, client):
        await client.connect()
        new_psk = await client.renew_psk()
        assert new_psk == box.psk.hex()
        assert box.psk != PSK
        assert await _wait_for(lambda: client.is_connected() and client.connections == 2)
        assert client.auth_failures == 0


@pytest.mark.asyncio
async def test_renew_psk_failure_keeps_old_key():
    async with _box_and_client() as (box, client):
        await client.connect()
        box.renew_fails = True
        with pytest.raises(RequestFailed) as err:
            await client.renew_psk()
        assert err.value.code == "internalError"
        assert box.psk == PSK
        assert client.is_connected()


# ---------------------------------------------------------------------------
# Rate limit
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_mock_enforces_rate_limit():
    """Sanity check of the mock: a burst without limiter gets the session closed."""
    async with _box_and_client(request_timeout=0.5, box_rate_limit=4) as (box, client):
        await client.connect()
        results = await asyncio.gather(*(client.get_charge_mode() for _ in range(8)),
                                       return_exceptions=True)
        assert box.rate_limit_closes == 1
        assert any(isinstance(r, Exception) for r in results)


@pytest.mark.asyncio
async def test_client_limiter_keeps_within_rate_limit():
    async with _box_and_client(rate_limiter=RateLimiter(4, 1.05), box_rate_limit=4) as (box, client):
        await client.connect()
        results = await asyncio.gather(*(client.get_charge_mode() for _ in range(6)))
        assert results == ["solar"] * 6
        assert box.rate_limit_closes == 0
