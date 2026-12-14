#
# Tests for Enpal Webparser - Enpal API client (api/enpal_api_client.py)
#
# Runs the client against the in-process mock box (enpal_api_mock.py):
# PSK status and enrolment, encrypted session, snapshot and stream, split
# responses, request timeouts, reconnect, wallbox errors, PSK renewal with
# a pending key, session limit and rate limit. Tests marked "first draft"
# run the mock in its legacy mode to cover the client's fallbacks.
#
# To run: pytest custom_components/enpal_webparser/tests/test_enpal_api_client.py
#

import asyncio
import contextlib
import json
import os
import time

import aiohttp
import pytest

from custom_components.enpal_webparser.api.enpal_api_client import (
    ApiNotSupported,
    CannotConnect,
    EnpalLocalApiClient,
    EnrolmentClosed,
    HandshakeDropped,
    PskAuthFailed,
    PskNotConfigured,
    PskStatus,
    RateLimiter,
    RequestFailed,
    RequestTimeout,
    SessionLimitReached,
    WallboxError,
    enrol,
    host_from_url,
    is_psk_status_answer,
    open_session,
    parse_psk,
    parse_psk_status,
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
                       rate_limit=client_kwargs.pop("box_rate_limit", 100),
                       legacy=client_kwargs.pop("legacy", False))
    await box.start()
    session = aiohttp.ClientSession()
    options = dict(settle_time=0.05, snapshot_timeout=2, connect_wait=5,
                   backoff=(0.05,), handshake_timeout=2, request_timeout=1,
                   rate_limiter=RateLimiter(100, 1.0), heartbeat=None,
                   rate_limit_pause=0.3)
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


def test_parse_psk_status_object():
    status = parse_psk_status(
        '{"smartEnergyManagerVersion": "9.1.0", "customIntegrationInterfaceVersion": "0.2.0",'
        ' "enrolmentFor": 312, "pskConfigured": false, "futureField": 1}'
    )
    assert status == PskStatus(enrolment_for=312, psk_configured=False,
                               box_version="9.1.0", api_version="0.2.0")


def test_parse_psk_status_bare_number_of_first_draft():
    assert parse_psk_status(" 540\n") == PskStatus(enrolment_for=540, first_draft=True)


def test_parse_psk_status_object_has_no_window_cap():
    assert parse_psk_status('{"enrolmentFor": 900}').enrolment_for == 900


@pytest.mark.parametrize("body", [
    "<html>", "-1", "99999", "{}", "[]", '{"enrolmentFor": true}',
    '{"enrolmentFor": -5, "pskConfigured": true}', "{broken",
    '{"enrolmentFor": null}', '{"enrolmentFor": []}', '{"enrolmentFor": {}}',
    '{"enrolmentFor": "soon"}', '{"enrolmentFor": 1e400}', "1e400", "nan",
    "{" * 5000 + "}" * 5000,
])
def test_parse_psk_status_rejects(body):
    with pytest.raises(ValueError):
        parse_psk_status(body)


def test_is_psk_status_answer():
    assert is_psk_status_answer("0")
    assert is_psk_status_answer(" 540\n")
    assert is_psk_status_answer('{"enrolmentFor": 0, "pskConfigured": true}')
    assert not is_psk_status_answer("<html>")
    assert not is_psk_status_answer("-1")
    assert not is_psk_status_answer("99999")
    assert not is_psk_status_answer('{"status": "ok"}')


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
        status = await psk_status(session, box.host)
        assert status == PskStatus(enrolment_for=540, psk_configured=False,
                                   box_version="9.1.0", api_version="0.2.0")
        psk = await enrol(session, box.host)
        assert len(psk) == 32
        assert psk == box.psk
        # The window closes after one enrolment.
        status = await psk_status(session, box.host)
        assert status.enrolment_for == 0
        assert status.psk_configured is True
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


async def _server_side(box):
    """The mock's end of the session; it registers right after the handshake."""
    for _ in range(100):
        if box.sessions:
            return next(iter(box.sessions))
        await asyncio.sleep(0.01)
    raise AssertionError("the mock registered no session")


@pytest.mark.asyncio
async def test_message_longer_than_one_noise_message_ends_the_session():
    """Refused by aiohttp before it is buffered (its default allows 4 MiB)."""
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        channel = await open_session(session, box.host, PSK, timeout=2)
        await (await _server_side(box)).ws.send_bytes(bytes(70_000))
        with pytest.raises(CannotConnect):
            await asyncio.wait_for(channel.receive(), timeout=5)
        await channel.close()


@pytest.mark.asyncio
async def test_full_size_noise_message_is_accepted():
    """65519 bytes of plaintext plus the tag: exactly one Noise message."""
    from custom_components.enpal_webparser.api.enpal_api_session import MAX_PLAINTEXT

    # The mock encodes with json.dumps defaults (", " and ": ").
    message = {"type": "pad", "data": ""}
    message["data"] = "a" * (MAX_PLAINTEXT - len(json.dumps(message).encode("utf-8")))
    assert len(json.dumps(message).encode("utf-8")) == MAX_PLAINTEXT
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        channel = await open_session(session, box.host, PSK, timeout=2)
        await (await _server_side(box)).send(message)
        assert await asyncio.wait_for(channel.receive(), timeout=5) == message
        await channel.close()


@pytest.mark.asyncio
async def test_psk_status_of_first_draft():
    box = MockEnpalBox(psk=None, enrol_window=120, legacy=True)
    async with box, aiohttp.ClientSession() as session:
        assert await psk_status(session, box.host) == PskStatus(enrolment_for=120,
                                                                first_draft=True)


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
async def test_no_psk_configured_on_first_draft():
    async with MockEnpalBox(psk=None, legacy=True) as box, aiohttp.ClientSession() as session:
        with pytest.raises(PskNotConfigured):
            await open_session(session, box.host, PSK, timeout=2)


@pytest.mark.asyncio
async def test_session_404_without_the_api_is_not_supported():
    """Firmware without the interface answers 404 on every path."""
    app = aiohttp.web.Application()
    server = aiohttp.test_utils.TestServer(app)
    await server.start_server()
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ApiNotSupported):
                await open_session(session, f"{server.host}:{server.port}", PSK, timeout=2)
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_wrong_psk_is_auth_failure():
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        with pytest.raises(PskAuthFailed):
            await open_session(session, box.host, os.urandom(32), timeout=2)
        assert box.rejected_handshakes == 1


@pytest.mark.asyncio
async def test_handshake_closed_without_code_is_no_auth_failure():
    """A box on the revised draft reports a wrong PSK with 4001; a plain close
    is a connection problem."""
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        box.close_code_for_wrong_psk = None
        with pytest.raises(HandshakeDropped) as err:
            await open_session(session, box.host, os.urandom(32), timeout=2)
        assert isinstance(err.value, CannotConnect)
        assert not isinstance(err.value, PskAuthFailed)


@pytest.mark.asyncio
async def test_wrong_psk_on_first_draft_is_auth_failure():
    """First draft: no close code, the bare-number status identifies the box."""
    async with MockEnpalBox(psk=PSK, legacy=True) as box, aiohttp.ClientSession() as session:
        with pytest.raises(PskAuthFailed):
            await open_session(session, box.host, os.urandom(32), timeout=2)


@pytest.mark.asyncio
async def test_client_counts_auth_failures_on_first_draft():
    async with _box_and_client(client_psk=os.urandom(32), connect_wait=1,
                               legacy=True) as (box, client):
        assert await client.connect() is False
        assert isinstance(client.last_error, PskAuthFailed)
        assert await _wait_for(lambda: client.auth_failures >= 2)


@pytest.mark.asyncio
async def test_session_limit_is_reported():
    box = MockEnpalBox(psk=PSK, max_sessions=1)
    async with box, aiohttp.ClientSession() as session:
        channel = await open_session(session, box.host, PSK, timeout=2)
        try:
            with pytest.raises(SessionLimitReached) as err:
                await open_session(session, box.host, PSK, timeout=2)
            assert isinstance(err.value, CannotConnect)
        finally:
            await channel.close()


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
async def test_snapshot_end_is_taken_from_last_flag():
    """With `last` the client does not wait for a quiet period."""
    async with _box_and_client(settle_time=5, snapshot_timeout=8) as (box, client):
        start = time.monotonic()
        assert await client.connect() is True
        assert time.monotonic() - start < 2
        ids = {make_id(s["name"]) for s in (await client.fetch_data())["sensors"]}
        assert "status_wallbox_connector_1" in ids


@pytest.mark.asyncio
async def test_snapshot_without_last_flag_waits_for_quiet_period():
    """First draft: no `last` in the stream."""
    async with _box_and_client(legacy=True, settle_time=0.3) as (box, client):
        start = time.monotonic()
        assert await client.connect() is True
        assert time.monotonic() - start >= 0.3
        ids = {make_id(s["name"]) for s in (await client.fetch_data())["sensors"]}
        assert "status_wallbox_connector_1" in ids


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
        client.missing_grace = 0.3
        client.set_data_callback(_callback)
        await client.connect()
        pushed.clear()
        await box.push([make_value("Energy.Grid.Import.Lifetime", None, device_type="inverter",
                                   status="missing")])
        # After the grace period it shows as unavailable, never as 0.
        assert await _wait_for(lambda: pushed)
        sensor = {make_id(s["name"]): s for s in pushed[-1]["sensors"]}[
            "inverter_energy_grid_import_lifetime"]
        assert sensor["available"] is False
        assert sensor["value"] is None
        assert client.status_counts()["missing"] == 2


def _grid_import(client):
    return {make_id(s["name"]): s for s in client.sensors()}["inverter_energy_grid_import_lifetime"]


@pytest.mark.asyncio
async def test_briefly_missing_value_keeps_the_last_value():
    # The box drops Energy.Grid.Import.Lifetime for a few seconds now and
    # then (rate-of-change check); the entity must not flicker.
    async with _box_and_client() as (box, client):
        client.missing_grace = 1.0
        await client.connect()
        await box.push([make_value("Energy.Grid.Import.Lifetime", None, device_type="inverter",
                                   status="missing")])
        await asyncio.sleep(0.3)
        held = _grid_import(client)
        assert held["available"] is not False and held["value"] == 4711.5

        await box.push([make_value("Energy.Grid.Import.Lifetime", 4711.6, "kWh", "inverter")])
        assert await _wait_for(lambda: _grid_import(client)["value"] == 4711.6)
        # The hold ended with the valid value: no late "unavailable".
        await asyncio.sleep(1.2)
        assert _grid_import(client)["available"] is not False
        assert _grid_import(client)["value"] == 4711.6


@pytest.mark.asyncio
async def test_state_reading_is_held_longer_than_a_measurement():
    # The box reads Inverter.System.State only every ~500 s and reports it as
    # missing for an hour in between; state readings (no unit) keep their
    # value for the long hold time, measurements only for the short one.
    async with _box_and_client() as (box, client):
        client.missing_grace = 0.3
        client.state_missing_grace = 1.5
        await client.connect()
        await box.push([make_value("Inverter.System.State", 6, device_type="inverter")])

        def _state():
            return {make_id(s["name"]): s for s in client.sensors()}

        assert await _wait_for(lambda: "inverter_system_state_decimal" in _state())
        stale = "Time difference between values is too large. 503 Seconds."
        missing = make_value("Inverter.System.State", None, device_type="inverter",
                             status="missing")
        missing["reason"] = stale
        await box.push([missing, make_value("Energy.Grid.Import.Lifetime", None,
                                            device_type="inverter", status="missing")])
        assert await _wait_for(lambda: _grid_import(client)["available"] is False)
        held = _state()
        assert held["inverter_system_state_decimal"]["available"] is not False
        assert held["inverter_system_state_grid_connected"]["available"] is not False
        assert await _wait_for(
            lambda: _state()["inverter_system_state_decimal"]["available"] is False, timeout=3)


def test_default_hold_times():
    from custom_components.enpal_webparser.api import enpal_api_client as m
    assert m.MISSING_GRACE == 120
    assert m.STATE_MISSING_GRACE == 7200


@pytest.mark.asyncio
async def test_missing_value_repeated_within_grace_expires_once():
    async with _box_and_client() as (box, client):
        client.missing_grace = 0.5
        await client.connect()
        for _ in range(3):  # the box keeps reporting it as missing
            await box.push([make_value("Energy.Grid.Import.Lifetime", None,
                                       device_type="inverter", status="missing")])
            await asyncio.sleep(0.1)
        assert _grid_import(client)["value"] == 4711.5
        assert await _wait_for(lambda: _grid_import(client)["available"] is False, timeout=2)
        assert _grid_import(client)["value"] is None


def _counters(consumption_status="unsupported", battery=True):
    values = [
        make_value("Energy.Production.Total.Lifetime", 41772.95, "kWh", "inverter"),
        make_value("Energy.Grid.Import.Lifetime", 19305.27, "kWh", "inverter"),
        make_value("Energy.Grid.Export.Lifetime", 22264.76, "kWh", "inverter"),
        make_value("Power.DC.Total", 0, "W", "inverter"),
    ]
    if battery:
        values += [make_value("Energy.Battery.Discharge.Lifetime", 8270.81, "kWh", "battery"),
                   make_value("Energy.Battery.Charge.Lifetime", 8471.7, "kWh", "battery")]
    if consumption_status == "available":
        values.append(make_value("Energy.Consumption.Total.Lifetime", 38612.66, "kWh", "site"))
    elif consumption_status:
        values.append(make_value("Energy.Consumption.Total.Lifetime", None, device_type="inverter",
                                 status=consumption_status))
    return values


def _consumption(client):
    return {make_id(s["name"]): s for s in client.sensors()}.get(
        "site_data_energy_consumption_total_lifetime")


@pytest.mark.asyncio
async def test_total_consumption_is_calculated_when_unsupported():
    # Values of the live box (Huawei): the web page shows 38612.66 kWh.
    async with _box_and_client(values=_counters()) as (box, client):
        await client.connect()
        sensor = _consumption(client)
        assert sensor is not None and sensor["available"] is not False
        assert sensor["value"] == 38612.57
        assert sensor["unit"] == "kWh" and sensor["device_class"] == "energy"

        await box.push([make_value("Energy.Grid.Import.Lifetime", 19306.27, "kWh", "inverter")])
        assert await _wait_for(lambda: _consumption(client)["value"] == 38613.57)


@pytest.mark.asyncio
async def test_calculated_consumption_never_goes_down():
    # Export arrives before the matching production: the sum dips briefly,
    # which a total_increasing sensor would read as a meter reset.
    async with _box_and_client(values=_counters()) as (box, client):
        await client.connect()
        await box.push([make_value("Energy.Grid.Export.Lifetime", 22265.76, "kWh", "inverter")])
        await asyncio.sleep(0.2)
        assert _consumption(client)["value"] == 38612.57
        await box.push([make_value("Energy.Production.Total.Lifetime", 41775.95, "kWh", "inverter")])
        assert await _wait_for(lambda: _consumption(client)["value"] == 38614.57)


@pytest.mark.asyncio
async def test_box_value_for_total_consumption_wins():
    async with _box_and_client(values=_counters("available")) as (box, client):
        await client.connect()
        assert _consumption(client)["value"] == 38612.66


@pytest.mark.asyncio
async def test_occasional_box_value_is_ignored_once_unsupported():
    # Live Huawei box (firmware 8.53): the value is unsupported, but every few
    # minutes one packet carries it as available. In December 2026 that value
    # jumped by 2660 kWh and froze; only the calculation counts.
    async with _box_and_client(values=_counters()) as (box, client):
        await client.connect()
        assert _consumption(client)["value"] == 38612.57
        await box.push([make_value("Energy.Consumption.Total.Lifetime", 41375.33, "kWh", "site")])
        await asyncio.sleep(0.2)
        assert _consumption(client)["value"] == 38612.57
        await box.push([make_value("Energy.Grid.Import.Lifetime", 19306.27, "kWh", "inverter")])
        assert await _wait_for(lambda: _consumption(client)["value"] == 38613.57)


@pytest.mark.asyncio
async def test_box_value_before_unsupported_does_not_pin_the_counter():
    # The first packet carries the (wrong) box value; once the box reports the
    # value as unsupported, the calculation takes over even though it is lower.
    async with _box_and_client(values=_counters("available")) as (box, client):
        await client.connect()
        assert _consumption(client)["value"] == 38612.66
        await box.push([make_value("Energy.Consumption.Total.Lifetime", None,
                                   device_type="inverter", status="unsupported"),
                        make_value("Power.DC.Total", 5, "W", "inverter")])
        assert await _wait_for(lambda: _consumption(client)["value"] == 38612.57)
        assert _consumption(client)["available"] is not False


@pytest.mark.asyncio
async def test_calculated_consumption_without_battery():
    async with _box_and_client(values=_counters(battery=False)) as (box, client):
        await client.connect()
        assert _consumption(client)["value"] == round(41772.95 + 19305.27 - 22264.76, 2)


@pytest.mark.asyncio
async def test_calculated_consumption_unavailable_when_a_term_stays_missing():
    async with _box_and_client(values=_counters()) as (box, client):
        client.missing_grace = 0.3
        await client.connect()
        await box.push([make_value("Energy.Grid.Import.Lifetime", None, device_type="inverter",
                                   status="missing")])
        await asyncio.sleep(0.1)
        assert _consumption(client)["available"] is not False  # held during the grace
        assert await _wait_for(lambda: _consumption(client)["available"] is False, timeout=2)
        await box.push([make_value("Energy.Grid.Import.Lifetime", 19305.3, "kWh", "inverter")])
        assert await _wait_for(lambda: _consumption(client)["available"] is not False)
        assert _consumption(client)["value"] == 38612.6


@pytest.mark.asyncio
async def test_close_cancels_pending_missing_holds():
    async with _box_and_client() as (box, client):
        client.missing_grace = 30
        await client.connect()
        await box.push([make_value("Energy.Grid.Import.Lifetime", None, device_type="inverter",
                                   status="missing")])
        assert await _wait_for(lambda: client._missing_timers)  # noqa: SLF001
        await client.close()
        assert not client._missing_timers  # noqa: SLF001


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
async def test_values_request_reports_unknown_keys_one_by_one():
    async with _box_and_client() as (box, client):
        await client.connect()
        results = await client.get_values(["Power.DC.Total", "LTE.Fail-over.Message.0"])
        assert [r["status"] for r in results] == ["available", "unknown"]
        assert results[1]["key"] == "LTE.Fail-over.Message.0"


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
        assert await _wait_for(lambda: client.is_connected() and client.connections == 2)
        # The reconnect with the new key made it the only valid one.
        assert box.psk.hex() == new_psk
        assert box.pending_psk is None
        assert client.auth_failures == 0
        async with aiohttp.ClientSession() as session:
            with pytest.raises(PskAuthFailed):
                await open_session(session, box.host, PSK, timeout=2)


@pytest.mark.asyncio
async def test_former_psk_works_while_renewed_one_is_pending():
    """A client that missed the renewal answer is not locked out."""
    async with MockEnpalBox(psk=PSK) as box, aiohttp.ClientSession() as session:
        box.pending_psk = os.urandom(32)
        channel = await open_session(session, box.host, PSK, timeout=2)
        await channel.close()
        assert box.psk == PSK
        assert box.pending_psk is not None


@pytest.mark.asyncio
async def test_renew_psk_failure_keeps_old_key():
    async with _box_and_client() as (box, client):
        await client.connect()
        box.renew_fails = True
        with pytest.raises(RequestFailed) as err:
            await client.renew_psk()
        assert err.value.code == "renewalFailed"
        assert err.value.message == "Mock: key not stored."
        assert box.psk == PSK
        assert box.pending_psk is None
        assert client.is_connected()


# ---------------------------------------------------------------------------
# Rate limit
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rate_limited_requests_are_sent_again():
    """Part of a burst without limiter is declined; the client repeats it."""
    async with _box_and_client(box_rate_limit=4, rate_limit_pause=1.0) as (box, client):
        await client.connect()
        await asyncio.sleep(1.1)  # start-up messages out of the window
        results = await asyncio.gather(*(client.get_charge_mode() for _ in range(6)))
        assert results == ["solar"] * 6
        assert box.rate_limited >= 1
        assert client.is_connected()


@pytest.mark.asyncio
async def test_rate_limit_error_after_retries():
    async with _box_and_client(box_rate_limit=4) as (box, client):
        await client.connect()
        box.rate_limit = 0  # turn every message away
        with pytest.raises(RequestFailed) as err:
            await client.get_charge_mode()
        assert err.value.code == "rateLimited"
        assert box.rate_limited == 3
        assert client.is_connected()


@pytest.mark.asyncio
async def test_client_limiter_keeps_within_rate_limit():
    async with _box_and_client(rate_limiter=RateLimiter(4, 1.05), box_rate_limit=4) as (box, client):
        await client.connect()
        results = await asyncio.gather(*(client.get_charge_mode() for _ in range(6)))
        assert results == ["solar"] * 6
        assert box.rate_limited == 0


@pytest.mark.asyncio
async def test_failed_background_task_is_logged(caplog):
    """An unexpected error in a spawned task must reach the log."""
    client = EnpalLocalApiClient(None, "http://192.168.1.50", PSK)

    async def _broken():
        raise RuntimeError("key store broken")

    task = client._spawn(_broken())
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)
    assert "Background task" in caplog.text
    assert "key store broken" in caplog.text
    assert task not in client._tasks
