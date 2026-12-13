"""Client for the official local Enpal API (custom integration interface).

The Enpal Box serves an encrypted WebSocket session once a pre-shared key
(PSK) has been set up. Every WebSocket message is binary and carries one
Noise transport message whose plaintext is a JSON object with a ``type``.

This client keeps one long-lived session per config entry:

* After the Noise handshake it enables the live value stream and keeps the
  latest value per key. Changes are pushed to Home Assistant through the
  data callback; ``fetch_data`` only returns the current state.
* Request/response style messages (key list, wallbox control, PSK renewal)
  are matched by a correlation id, may arrive in several parts and have a
  timeout each.
* Outgoing messages are rate limited, the connection is re-established with
  a growing back-off, and pending requests fail cleanly when it drops.

The PSK is a secret: it is never logged, not even shortened.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlsplit

import aiohttp
from noise.connection import NoiseConnection

from .base import EnpalApiClient
from .enpal_api_mapping import api_value_to_sensors, build_sensor_list, unavailable_copies

_LOGGER = logging.getLogger(__name__)

NOISE_SESSION_PROTOCOL = b"Noise_NNpsk0_25519_ChaChaPoly_BLAKE2s"
NOISE_ENROL_PROTOCOL = b"Noise_NN_25519_ChaChaPoly_BLAKE2s"

STATUS_PATH = "/api/psk/status"
ENROL_PATH = "/api/psk/enrol"
SESSION_PATH = "/api/custom/session"

PSK_LENGTH = 32
# Largest plaintext per message: a Noise message holds at most 65535 bytes,
# 16 of which are taken by the authentication tag.
MAX_PLAINTEXT = 65519
# Upper bound of the enrolment window in seconds.
MAX_ENROL_WINDOW = 600
# WebSocket close code of the box for a handshake with a wrong PSK.
CLOSE_CODE_PSK_REJECTED = 4001
# Interval of the client's WebSocket ping in seconds.
DEFAULT_HEARTBEAT = 30
# Retries of a request the box declined because of the rate limit.
RATE_LIMIT_RETRIES = 2

# Seconds a reading keeps its last value while the box reports it as not
# available. The box drops values for short moments (e.g. its rate-of-change
# check rejects Energy.Grid.Import.Lifetime above about 350 W of import);
# only a longer gap shows as unavailable.
MISSING_GRACE = 60

# Total consumption counter. Huawei based boxes report it as unsupported; the
# box's web page calculates it from the other lifetime counters (kWh):
# production + grid import + battery discharge - grid export - battery charge.
CONSUMPTION_LIFETIME_KEY = "Energy.Consumption.Total.Lifetime"
CONSUMPTION_TERMS = (
    ("Energy.Production.Total.Lifetime", 1),
    ("Energy.Grid.Import.Lifetime", 1),
    ("Energy.Battery.Discharge.Lifetime", 1),
    ("Energy.Grid.Export.Lifetime", -1),
    ("Energy.Battery.Charge.Lifetime", -1),
)
# Statuses meaning the device does not have the reading at all (counts as 0
# in the calculation, e.g. the battery terms of a system without battery).
_STATUS_NOT_PRESENT = ("unsupported", "notApplicable")


def _is_available(value: Dict[str, Any]) -> bool:
    return value.get("status", "available") == "available"


def _value_kwh(value: Dict[str, Any]) -> Optional[float]:
    """Energy value in kWh, None if not numeric or in an unknown unit."""
    number = value.get("value")
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return None
    unit = value.get("unit")
    if unit == "Wh":
        return number / 1000
    if unit == "MWh":
        return number * 1000
    return float(number) if unit in (None, "kWh") else None

CHARGE_MODES = ("eco", "fast", "solar", "smart")

DATA_SOURCE = "enpal_api"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class EnpalApiError(Exception):
    """Base class of all errors of the Enpal API client."""


class CannotConnect(EnpalApiError):
    """The box is not reachable (network, timeout, connection lost)."""


class ApiNotSupported(EnpalApiError):
    """The box does not serve the Enpal API (firmware too old)."""


class PskNotConfigured(EnpalApiError):
    """The session endpoint answers 404: no PSK has been set up yet."""


class PskAuthFailed(EnpalApiError):
    """The box rejected the PSK during the handshake (close code 4001)."""


class SessionLimitReached(CannotConnect):
    """The box serves the maximum number of sessions (HTTP 503)."""


class HandshakeDropped(CannotConnect):
    """The connection ended during the handshake without a reason.

    A rejected PSK is reported with its own close code, so this is a network
    problem or a restart of the box.
    """


class EnrolmentClosed(EnpalApiError):
    """The PSK setup window is not open."""


class ProtocolError(EnpalApiError):
    """The box sent something this client does not understand."""


class RequestTimeout(EnpalApiError):
    """No (complete) answer to a request in time."""


class RequestFailed(EnpalApiError):
    """The box answered a request with an ``error`` message."""

    def __init__(self, code: str, message: Optional[str] = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


class WallboxError(EnpalApiError):
    """A wallbox request was answered with an error (unavailable/failed)."""

    def __init__(self, code: str, message: Optional[str] = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


# Errors that count towards "the PSK is probably wrong".
AUTH_ERRORS = (PskAuthFailed, PskNotConfigured)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def host_from_url(url: str) -> str:
    """'http://192.168.1.5/deviceMessages' -> '192.168.1.5' (port/IPv6 kept)."""
    text = (url or "").strip()
    if "://" not in text:
        text = "http://" + text
    netloc = urlsplit(text).netloc
    if not netloc:
        raise ValueError("no host in URL")
    return netloc


def parse_psk(text: str) -> bytes:
    """Validate a PSK given as 64 hexadecimal digits."""
    cleaned = (text or "").strip().lower()
    if len(cleaned) != 2 * PSK_LENGTH:
        raise ValueError("PSK must be 64 hexadecimal digits")
    try:
        return bytes.fromhex(cleaned)
    except ValueError:
        raise ValueError("PSK must be 64 hexadecimal digits") from None


_NETWORK_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, OSError)


@dataclass(frozen=True)
class PskStatus:
    """Answer of the PSK status endpoint.

    ``enrolment_for`` is the number of seconds the setup window is still
    open (0 = closed). The other fields are only known from boxes that
    answer with a JSON object. Boxes on the first draft of the interface
    answer with the bare number (``first_draft``); they also close a
    handshake with a wrong PSK without a close code.
    """

    enrolment_for: int
    psk_configured: Optional[bool] = None
    box_version: Optional[str] = None
    api_version: Optional[str] = None
    first_draft: bool = False


def _seconds(value: Any, limit: Optional[int] = None) -> int:
    """Non-negative number of seconds (raises ValueError only)."""
    if isinstance(value, bool):
        raise ValueError("not a number of seconds")
    try:
        seconds = int(float(value))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("not a number of seconds") from None
    if seconds < 0 or (limit is not None and seconds > limit):
        raise ValueError("number of seconds out of range")
    return seconds


def parse_psk_status(text: str) -> PskStatus:
    """Parse the body of the PSK status endpoint (raises ValueError only)."""
    stripped = (text or "").strip()
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except (ValueError, RecursionError):
            raise ValueError("status object is not valid JSON") from None
        if not isinstance(data, dict) or "enrolmentFor" not in data:
            raise ValueError("status object without enrolment time")
        configured = data.get("pskConfigured")
        box_version = data.get("smartEnergyManagerVersion")
        api_version = data.get("customIntegrationInterfaceVersion")
        return PskStatus(
            enrolment_for=_seconds(data["enrolmentFor"]),
            psk_configured=configured if isinstance(configured, bool) else None,
            box_version=str(box_version) if box_version not in (None, "") else None,
            api_version=str(api_version) if api_version not in (None, "") else None,
        )
    # A bare number is a weak marker; only plausible window lengths count.
    return PskStatus(enrolment_for=_seconds(stripped, MAX_ENROL_WINDOW), first_draft=True)


async def psk_status(session: aiohttp.ClientSession, host: str, timeout: float = 10) -> PskStatus:
    """Read the PSK status endpoint (setup window, PSK state, versions)."""
    url = f"http://{host}{STATUS_PATH}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status == 404:
                raise ApiNotSupported("PSK status endpoint not found")
            if resp.status != 200:
                raise ProtocolError(f"PSK status: HTTP {resp.status}")
            text = await resp.text()
    except EnpalApiError:
        raise
    except _NETWORK_ERRORS as err:
        raise CannotConnect(f"PSK status not reachable: {type(err).__name__}") from err
    try:
        return parse_psk_status(text)
    except ValueError:
        raise ProtocolError("PSK status: answer not understood") from None


def is_psk_status_answer(text: str) -> bool:
    """Whether a body looks like an answer of the PSK status endpoint."""
    try:
        parse_psk_status(text)
    except ValueError:
        return False
    return True


async def enrol(session: aiohttp.ClientSession, host: str, timeout: float = 15) -> bytes:
    """Run the unauthenticated key exchange and return the new PSK.

    Every enrolment makes the box generate a fresh PSK and invalidates the
    previous one for all clients.
    """
    url = f"ws://{host}{ENROL_PATH}"
    try:
        async with asyncio.timeout(timeout):
            ws = await session.ws_connect(url, autoping=True)
    except aiohttp.WSServerHandshakeError as err:
        if err.status in (403, 404, 410):
            raise EnrolmentClosed(f"enrolment endpoint answered HTTP {err.status}") from err
        raise ProtocolError(f"enrolment: HTTP {err.status}") from err
    except _NETWORK_ERRORS as err:
        raise CannotConnect(f"enrolment not reachable: {type(err).__name__}") from err

    try:
        noise = NoiseConnection.from_name(NOISE_ENROL_PROTOCOL)
        noise.set_as_initiator()
        noise.start_handshake()
        try:
            await ws.send_bytes(bytes(noise.write_message()))
            async with asyncio.timeout(timeout):
                msg = await ws.receive()
        except _NETWORK_ERRORS as err:
            raise EnrolmentClosed("connection closed during enrolment") from err
        if msg.type != aiohttp.WSMsgType.BINARY:
            raise EnrolmentClosed("box closed the enrolment without a key")
        try:
            psk = bytes(noise.read_message(bytes(msg.data)))
        except Exception as err:  # noqa: BLE001 - any Noise failure
            raise ProtocolError("enrolment answer could not be decrypted") from err
        if len(psk) != PSK_LENGTH:
            raise ProtocolError(f"enrolment returned {len(psk)} bytes instead of {PSK_LENGTH}")
        return psk
    finally:
        if not ws.closed:
            await ws.close()


class RateLimiter:
    """Allow at most ``max_calls`` within any ``period`` seconds."""

    def __init__(self, max_calls: int = 4, period: float = 1.1,
                 clock: Callable[[], float] = time.monotonic):
        self._max_calls = max_calls
        self._period = period
        self._clock = clock
        self._times: deque = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                while self._times and now - self._times[0] >= self._period:
                    self._times.popleft()
                if len(self._times) < self._max_calls:
                    self._times.append(now)
                    return
                await asyncio.sleep(self._period - (now - self._times[0]))


class NoiseChannel:
    """An established, encrypted session on top of a WebSocket."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse, noise: NoiseConnection):
        self._ws = ws
        self._noise = noise
        # Encryption uses a nonce counter: messages must leave in the order
        # they were encrypted, so encrypt+send is one critical section.
        self._send_lock = asyncio.Lock()

    @property
    def closed(self) -> bool:
        return self._ws.closed

    async def send(self, message: Dict[str, Any]) -> None:
        plaintext = json.dumps(message, separators=(",", ":")).encode("utf-8")
        if len(plaintext) > MAX_PLAINTEXT:
            raise ProtocolError(f"message of {len(plaintext)} bytes exceeds the limit")
        async with self._send_lock:
            try:
                await self._ws.send_bytes(bytes(self._noise.encrypt(plaintext)))
            except _NETWORK_ERRORS as err:
                raise CannotConnect(f"send failed: {type(err).__name__}") from err

    async def receive(self) -> Optional[Dict[str, Any]]:
        """Next decrypted message, or None once the box closed the session."""
        while True:
            msg = await self._ws.receive()
            if msg.type == aiohttp.WSMsgType.BINARY:
                try:
                    plaintext = bytes(self._noise.decrypt(bytes(msg.data)))
                except Exception as err:  # noqa: BLE001 - any Noise failure
                    raise ProtocolError("message could not be decrypted") from err
                try:
                    message = json.loads(plaintext.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as err:
                    raise ProtocolError("message is not valid JSON") from err
                if not isinstance(message, dict):
                    raise ProtocolError("message is not a JSON object")
                return message
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING,
                            aiohttp.WSMsgType.CLOSED):
                return None
            if msg.type == aiohttp.WSMsgType.ERROR:
                raise CannotConnect(f"WebSocket error: {type(msg.data).__name__}")
            if msg.type == aiohttp.WSMsgType.TEXT:
                raise ProtocolError("unexpected text frame")
            # PING/PONG are answered by aiohttp itself.

    async def close(self) -> None:
        if not self._ws.closed:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001 - best effort
                pass


async def open_session(
    session: aiohttp.ClientSession,
    host: str,
    psk: bytes,
    timeout: float = 10,
    heartbeat: Optional[float] = DEFAULT_HEARTBEAT,
) -> NoiseChannel:
    """Open the session endpoint and run the NNpsk0 handshake."""
    url = f"ws://{host}{SESSION_PATH}"
    try:
        async with asyncio.timeout(timeout):
            ws = await session.ws_connect(url, heartbeat=heartbeat, autoping=True)
    except aiohttp.WSServerHandshakeError as err:
        if err.status == 404:
            raise await _session_not_found(session, host, timeout) from err
        if err.status == 503:
            raise SessionLimitReached(
                "the box serves the maximum number of sessions"
            ) from err
        raise ProtocolError(f"session endpoint answered HTTP {err.status}") from err
    except _NETWORK_ERRORS as err:
        raise CannotConnect(f"box not reachable: {type(err).__name__}") from err

    noise = NoiseConnection.from_name(NOISE_SESSION_PROTOCOL)
    noise.set_psks(psk)
    noise.set_as_initiator()
    noise.start_handshake()
    try:
        try:
            await ws.send_bytes(bytes(noise.write_message()))
            async with asyncio.timeout(timeout):
                msg = await ws.receive()
        except (asyncio.TimeoutError, TimeoutError) as err:
            raise ProtocolError("no handshake answer") from err
        except _NETWORK_ERRORS as err:
            raise await _handshake_dropped(
                session, host, timeout, "connection dropped during the handshake"
            ) from err
        if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING,
                        aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
            code = msg.data if msg.type == aiohttp.WSMsgType.CLOSE else ws.close_code
            if code == CLOSE_CODE_PSK_REJECTED:
                raise PskAuthFailed("the box rejected the PSK")
            raise await _handshake_dropped(
                session, host, timeout,
                f"connection closed during the handshake (code {code})",
            )
        if msg.type != aiohttp.WSMsgType.BINARY:
            raise ProtocolError("unexpected handshake answer")
        try:
            noise.read_message(bytes(msg.data))
        except Exception as err:  # noqa: BLE001 - any Noise failure
            raise ProtocolError("handshake answer could not be verified") from err
        if not noise.handshake_finished:
            raise ProtocolError("handshake did not finish")
    except BaseException:
        if not ws.closed:
            await ws.close()
        raise
    return NoiseChannel(ws, noise)


async def _handshake_dropped(session: aiohttp.ClientSession, host: str,
                             timeout: float, detail: str) -> EnpalApiError:
    """Explain a handshake that ended without the close code for a wrong PSK.

    Current boxes report a wrong PSK with its own close code, so such a drop
    is a connection problem. Boxes on the first draft of the interface just
    close the connection for a wrong PSK; there it stays an auth failure.
    """
    try:
        status = await psk_status(session, host, timeout=timeout)
    except EnpalApiError:
        return HandshakeDropped(detail)
    if status.first_draft:
        return PskAuthFailed(f"{detail}; the box probably rejected the PSK")
    return HandshakeDropped(detail)


async def _session_not_found(session: aiohttp.ClientSession, host: str,
                             timeout: float) -> EnpalApiError:
    """Explain a 404 of the session endpoint.

    The box answers 404 while no PSK is set up, but so does firmware without
    the Enpal API. The status endpoint tells the two apart.
    """
    try:
        status = await psk_status(session, host, timeout=timeout)
    except ApiNotSupported:
        return ApiNotSupported("the box does not serve the Enpal API")
    except EnpalApiError:
        return PskNotConfigured("session endpoint answered 404")
    if status.psk_configured is True:
        return ProtocolError("session endpoint answered 404 although a PSK is set up")
    return PskNotConfigured("no PSK is set up on the box")


@dataclass
class _Pending:
    future: asyncio.Future
    expected_type: str
    items: List[Any] = field(default_factory=list)


_SPLIT_RESPONSES = {
    "allValueKeysResponse": "keys",
    "valuesResponse": "results",
}

KeysCallback = Callable[[List[Dict[str, Any]]], Awaitable[None]]


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

class EnpalLocalApiClient(EnpalApiClient):
    """Push client for the official Enpal API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        psk: bytes,
        on_keys: Optional[KeysCallback] = None,
        *,
        request_timeout: float = 15,
        handshake_timeout: float = 10,
        settle_time: float = 1.0,
        snapshot_timeout: float = 10.0,
        connect_wait: float = 25.0,
        backoff: Sequence[float] = (2, 5, 10, 30, 60, 120, 300),
        heartbeat: Optional[float] = DEFAULT_HEARTBEAT,
        rate_limiter: Optional[RateLimiter] = None,
        rate_limit_pause: float = 1.0,
    ):
        if len(psk) != PSK_LENGTH:
            raise ValueError("PSK must be 32 bytes")
        self._session = session
        self._host = host_from_url(base_url)
        self._psk = psk
        self._on_keys = on_keys
        self._request_timeout = request_timeout
        self._handshake_timeout = handshake_timeout
        self._settle_time = settle_time
        self._snapshot_timeout = snapshot_timeout
        self._connect_wait = connect_wait
        self._backoff = tuple(backoff)
        self._heartbeat = heartbeat
        self._limiter = rate_limiter or RateLimiter()
        self._rate_limit_pause = rate_limit_pause

        self._data_callback: Optional[Callable[[Dict], Awaitable[None]]] = None
        self._channel: Optional[NoiseChannel] = None
        self._runner: Optional[asyncio.Task] = None
        self._tasks: set = set()
        self._attempt_done = asyncio.Event()
        self._closing = False
        self._connected = False
        self._ever_ready = False
        self._session_ready = False
        self._renewing = False

        self._corr_ids = itertools.count(1)
        self._pending: Dict[int, _Pending] = {}

        self._raw: Dict[str, Dict[str, Any]] = {}
        self._sensors_by_key: Dict[str, List[Dict[str, Any]]] = {}
        self._sensor_list: Optional[List[Dict[str, Any]]] = None
        # Readings held at their last value although the box reports them as
        # not available: since when, and the timer that ends the hold.
        self.missing_grace: float = MISSING_GRACE
        self._missing_since: Dict[str, float] = {}
        self._missing_timers: Dict[str, asyncio.TimerHandle] = {}
        # Highest calculated total consumption so far: the counter must not
        # go down when its terms arrive at slightly different times.
        self._consumption_floor: Optional[float] = None
        self._consumption_logged = False
        self._first_values_at: Optional[float] = None
        self._last_values_at: float = 0.0
        # Set by the `values` message that completes the initial snapshot.
        self._snapshot_complete = asyncio.Event()
        # Whether the box marks the end of a batch; boxes that do not are
        # handled by waiting for a quiet period instead.
        self._stream_marks_last = False
        self._known_keys: Optional[List[Dict[str, Any]]] = None

        self.auth_failures = 0
        self.last_error: Optional[EnpalApiError] = None
        self.connections = 0

    # -- properties -----------------------------------------------------

    @property
    def host(self) -> str:
        return self._host

    @property
    def known_keys(self) -> Optional[List[Dict[str, Any]]]:
        return self._known_keys

    def raw_value(self, key: str) -> Optional[Dict[str, Any]]:
        """Latest value message of a key as sent by the box."""
        return self._raw.get(key)

    def status_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for value in self._raw.values():
            status = str(value.get("status", "available"))
            counts[status] = counts.get(status, 0) + 1
        return counts

    # -- EnpalApiClient interface ---------------------------------------

    def set_data_callback(self, callback: Optional[Callable[[Dict], Awaitable[None]]]) -> None:
        self._data_callback = callback

    async def connect(self) -> bool:
        """Start the session task and wait for the first snapshot.

        Reconnects happen in the background; once the task runs this only
        reports the current state instead of blocking the coordinator.
        """
        if self._runner is not None and not self._runner.done():
            return self._connected
        self._closing = False
        self._attempt_done.clear()
        self._runner = asyncio.create_task(self._run(), name=f"enpal_api_{self._host}")
        try:
            async with asyncio.timeout(self._connect_wait):
                await self._attempt_done.wait()
        except (asyncio.TimeoutError, TimeoutError):
            _LOGGER.warning("[Enpal API] No complete snapshot from %s within %.0fs",
                            self._host, self._connect_wait)
        return self._connected

    async def wait_until_settled(self, max_auth_failures: int, timeout: float) -> bool:
        """Wait until connected or ``max_auth_failures`` handshakes failed.

        A single dropped handshake can also be a network hiccup; waiting for
        a repetition avoids asking the user for a new PSK too early.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if self._connected or self.auth_failures >= max_auth_failures:
                break
            if self.last_error is not None and not isinstance(self.last_error, AUTH_ERRORS):
                break
            await asyncio.sleep(0.1)
        return self._connected

    async def fetch_data(self) -> Dict:
        if not self._ever_ready:
            raise RuntimeError("No data from the Enpal API yet")
        return {"sensors": self.sensors(), "source": DATA_SOURCE}

    async def close(self) -> None:
        self._closing = True
        runner, self._runner = self._runner, None
        if runner is not None and not runner.done():
            runner.cancel()
            try:
                await runner
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        for task in list(self._tasks):
            task.cancel()
        for key in list(self._missing_timers):
            self._end_missing_hold(key)
        if self._channel is not None:
            await self._channel.close()
            self._channel = None
        self._fail_pending(CannotConnect("client closed"))
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def sensors(self) -> List[Dict[str, Any]]:
        if self._sensor_list is None:
            self._sensor_list = build_sensor_list(self._sensors_by_key)
        return self._sensor_list

    # -- requests -------------------------------------------------------

    async def request(self, message_type: str, payload: Optional[Dict[str, Any]] = None,
                      timeout: Optional[float] = None) -> Any:
        """Send a request and wait for its (assembled) response.

        Split responses (key list, values) return the joined items; all
        other responses return the message itself. A request the box declined
        because of the rate limit was not processed and is sent again
        after a short pause.
        """
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            try:
                return await self._request_once(message_type, payload, timeout)
            except RequestFailed as err:
                if err.code != "rateLimited" or attempt == RATE_LIMIT_RETRIES:
                    raise
                _LOGGER.debug("[Enpal API] %s hit the rate limit, sending it again",
                              message_type)
                await asyncio.sleep(self._rate_limit_pause)
        raise AssertionError("unreachable")

    async def _request_once(self, message_type: str, payload: Optional[Dict[str, Any]],
                            timeout: Optional[float]) -> Any:
        if self._channel is None or self._channel.closed:
            raise CannotConnect("not connected")
        corr_id = next(self._corr_ids)
        future = asyncio.get_running_loop().create_future()
        expected = message_type[: -len("Request")] + "Response"
        self._pending[corr_id] = _Pending(future, expected)
        try:
            await self._send({"type": message_type, "corrId": corr_id, **(payload or {})})
            async with asyncio.timeout(timeout or self._request_timeout):
                return await future
        except (asyncio.TimeoutError, TimeoutError):
            raise RequestTimeout(f"no answer to {message_type}") from None
        finally:
            self._pending.pop(corr_id, None)

    async def get_all_keys(self) -> List[Dict[str, Any]]:
        keys = await self.request("allValueKeysRequest")
        return [k for k in keys if isinstance(k, dict) and isinstance(k.get("key"), str)]

    async def get_values(self, keys: List[str]) -> List[Dict[str, Any]]:
        return await self.request("valuesRequest", {"keys": list(keys)})

    async def get_charge_mode(self) -> Optional[str]:
        response = await self.request("chargeModeRequest")
        self._raise_wallbox_error(response)
        return response.get("chargeMode")

    async def set_charge_mode(self, mode: str) -> None:
        if mode not in CHARGE_MODES:
            raise ValueError(f"unknown charge mode {mode}")
        self._raise_wallbox_error(
            await self.request("setChargeModeRequest", {"chargeMode": mode})
        )

    async def start_charging(self) -> None:
        self._raise_wallbox_error(await self.request("startChargingRequest"))

    async def stop_charging(self) -> None:
        self._raise_wallbox_error(await self.request("stopChargingRequest"))

    async def renew_psk(self) -> str:
        """Let the box generate a new PSK and return it as hex.

        The box persists the new key before answering and then closes every
        session. Until a session has been established with the new key the
        former one stays valid as well, so a lost answer does not lock the
        client out. The client switches to the new key right away; the
        reconnect that follows already uses it and makes it the only one.
        """
        self._renewing = True
        try:
            response = await self.request("renewPskRequest")
            if response.get("error"):
                raise RequestFailed("renewalFailed", str(response["error"]))
            psk_hex = response.get("psk")
            try:
                new_psk = parse_psk(psk_hex)
            except (ValueError, AttributeError):
                raise ProtocolError("renewal answer carries no valid PSK") from None
        except BaseException:
            self._renewing = False
            raise
        self._psk = new_psk
        _LOGGER.info("[Enpal API] PSK renewed; the box closes all sessions now")
        return psk_hex.strip().lower()

    @staticmethod
    def _raise_wallbox_error(response: Dict[str, Any]) -> None:
        error = response.get("error")
        if error:
            if not isinstance(error, dict):
                raise WallboxError("failed")
            raise WallboxError(str(error.get("code", "failed")), error.get("message"))

    # -- session handling -----------------------------------------------

    async def _run(self) -> None:
        attempt = 0
        previous_error: Optional[type] = None
        while not self._closing:
            self._session_ready = False
            try:
                await self._session_once()
                if not self._closing:
                    _LOGGER.info("[Enpal API] Session to %s closed by the box", self._host)
            except asyncio.CancelledError:
                raise
            except EnpalApiError as err:
                self.last_error = err
                if isinstance(err, AUTH_ERRORS):
                    self.auth_failures += 1
                level = logging.WARNING if type(err) is not previous_error else logging.DEBUG
                _LOGGER.log(level, "[Enpal API] Session to %s failed: %s (%s)",
                            self._host, err, type(err).__name__)
                previous_error = type(err)
            except Exception as err:  # noqa: BLE001 - keep the task alive
                self.last_error = ProtocolError(str(err))
                _LOGGER.exception("[Enpal API] Unexpected error in session to %s", self._host)
            finally:
                self._on_disconnect()
                self._attempt_done.set()
            if self._closing:
                break
            if self._session_ready:
                attempt = 0
                previous_error = None
            if self._renewing:
                delay = 1.0
            else:
                delay = self._backoff[min(attempt, len(self._backoff) - 1)]
                attempt += 1
            _LOGGER.debug("[Enpal API] Reconnecting to %s in %.0fs", self._host, delay)
            await asyncio.sleep(delay)

    async def _session_once(self) -> None:
        channel = await open_session(
            self._session, self._host, self._psk,
            timeout=self._handshake_timeout, heartbeat=self._heartbeat,
        )
        self._channel = channel
        self.connections += 1
        self.auth_failures = 0
        self.last_error = None
        self._first_values_at = None
        self._snapshot_complete.clear()
        self._stream_marks_last = False
        _LOGGER.info("[Enpal API] Session to %s established", self._host)

        opened = time.monotonic()
        snapshot = self._spawn(self._await_snapshot(opened))
        setup = self._spawn(self._after_connect())
        try:
            while True:
                message = await channel.receive()
                if message is None:
                    return
                self._dispatch(message)
        finally:
            for task in (snapshot, setup):
                task.cancel()
            await channel.close()

    async def _after_connect(self) -> None:
        try:
            await self._send({"type": "startValueStream"})
        except EnpalApiError as err:
            _LOGGER.debug("[Enpal API] Could not start the value stream: %s", err)
            return
        try:
            keys = await self.get_all_keys()
        except EnpalApiError as err:
            _LOGGER.info("[Enpal API] Key list not available: %s", err)
            return
        self._known_keys = keys
        if self._on_keys is not None:
            try:
                await self._on_keys(keys)
            except Exception:  # noqa: BLE001 - never break the session
                _LOGGER.exception("[Enpal API] Key list callback failed")

    async def _await_snapshot(self, opened: float) -> None:
        """Mark the session ready once the initial snapshot has arrived.

        The stream starts with all known values, possibly split over several
        messages; the last one is marked with ``last``. A box that does not
        mark it is assumed to be done once the stream has been quiet for
        ``settle_time``. Waiting ends after ``snapshot_timeout`` in any case.
        """
        while True:
            try:
                async with asyncio.timeout(min(0.1, self._settle_time / 2)):
                    await self._snapshot_complete.wait()
                break
            except (asyncio.TimeoutError, TimeoutError):
                pass
            now = time.monotonic()
            if (self._first_values_at is not None and not self._stream_marks_last
                    and now - self._last_values_at >= self._settle_time):
                break
            if now - opened >= self._snapshot_timeout:
                if self._first_values_at is None:
                    _LOGGER.warning("[Enpal API] No values received from %s", self._host)
                break
        self._session_ready = True
        self._ever_ready = True
        self._connected = True
        self._renewing = False
        self._attempt_done.set()
        if self._update_calculated_consumption():
            self._sensor_list = None
        await self._push()

    def _on_disconnect(self) -> None:
        self._connected = False
        self._channel = None
        self._fail_pending(CannotConnect("connection lost"))

    def _fail_pending(self, error: Exception) -> None:
        pending, self._pending = self._pending, {}
        for entry in pending.values():
            if not entry.future.done():
                entry.future.set_exception(error)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro, name=getattr(coro, "__qualname__", None))
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        """Forget a finished background task; log it if it failed.

        Without this an unexpected error (e.g. in the key tracking or the
        first push) would only surface as "Task exception was never
        retrieved" when the task is garbage collected.
        """
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("[Enpal API] Background task %s failed", task.get_name(),
                          exc_info=task.exception())

    async def _send(self, message: Dict[str, Any]) -> None:
        await self._limiter.acquire()
        channel = self._channel
        if channel is None or channel.closed:
            raise CannotConnect("not connected")
        await channel.send(message)

    # -- incoming messages ----------------------------------------------

    def _dispatch(self, message: Dict[str, Any]) -> None:
        message_type = message.get("type")
        if message_type == "values":
            self._on_values(message.get("values"))
            if "last" in message:
                self._stream_marks_last = True
                if message["last"] is True:
                    self._snapshot_complete.set()
        elif message_type == "error":
            self._on_error(message)
        elif isinstance(message_type, str) and message_type.endswith("Response"):
            self._on_response(message_type, message)
        else:
            _LOGGER.debug("[Enpal API] Ignoring message of type %r", message_type)

    def _on_values(self, values: Any) -> None:
        if not isinstance(values, list):
            return
        now = time.monotonic()
        if self._first_values_at is None:
            self._first_values_at = now
        self._last_values_at = now
        changed = False
        for value in values:
            if not isinstance(value, dict):
                continue
            key = value.get("key")
            if not isinstance(key, str) or not key:
                continue
            self._raw[key] = value
            if key == CONSUMPTION_LIFETIME_KEY:
                continue  # set below, from the box value or calculated
            if self._hold_missing(key, value, now):
                continue
            sensors = api_value_to_sensors(value, self._sensors_by_key.get(key))
            if sensors:
                self._sensors_by_key[key] = sensors
                changed = True
        if self._update_calculated_consumption():
            changed = True
        if changed:
            self._sensors_changed()

    # -- calculated total consumption -----------------------------------

    def _term_kwh(self, key: str) -> Optional[float]:
        """Current value of a consumption term in kWh, None if unknown now."""
        sensors = self._sensors_by_key.get(key)
        if not sensors:
            raw = self._raw.get(key)
            # Never had a value: only a reading the device does not have
            # counts as 0; anything else (e.g. missing) is unknown.
            return 0.0 if raw is None or raw.get("status") in _STATUS_NOT_PRESENT else None
        sensor = sensors[0]
        if sensor.get("available") is False:
            return None
        return _value_kwh(sensor)

    def _update_calculated_consumption(self) -> bool:
        """Calculate the total consumption counter when the box does not send it.

        Returns whether the sensor changed.
        """
        raw = self._raw.get(CONSUMPTION_LIFETIME_KEY)
        previous = self._sensors_by_key.get(CONSUMPTION_LIFETIME_KEY)
        box_total = _value_kwh(raw) if raw is not None and _is_available(raw) else None
        if box_total is not None:
            # Some boxes (e.g. Huawei) send the value only now and then and
            # report it as unsupported in between; it shares the floor with
            # the calculation so the counter never steps back between both.
            total = round(box_total, 2)
            stamp = raw.get("timestamp")
            device_type = raw.get("deviceType") or "site"
        else:
            # The initial values are complete only once the session is ready
            # (snapshot marked, stream quiet or timeout); a calculation before
            # that could miss terms and start too high.
            if not self._session_ready:
                return False
            total = 0.0
            for key, sign in CONSUMPTION_TERMS:
                term = self._term_kwh(key)
                if term is None:
                    if previous and all(s.get("available", True) for s in previous):
                        self._sensors_by_key[CONSUMPTION_LIFETIME_KEY] = unavailable_copies(previous)
                        return True
                    return False
                total += sign * term
            total = round(total, 2)
            stamps = [self._raw[k].get("timestamp") for k, _ in CONSUMPTION_TERMS
                      if k in self._raw and self._raw[k].get("timestamp")]
            stamp = max(stamps) if stamps else None
            device_type = "site"
            if not self._consumption_logged:
                self._consumption_logged = True
                _LOGGER.info("[Enpal API] The box does not send %s; calculating it from "
                             "production, grid and battery counters", CONSUMPTION_LIFETIME_KEY)
        if self._consumption_floor is not None and total < self._consumption_floor:
            total = self._consumption_floor
        self._consumption_floor = total
        if (previous and previous[0].get("available", True)
                and previous[0].get("value") == total):
            return False
        sensors = api_value_to_sensors({
            "status": "available", "key": CONSUMPTION_LIFETIME_KEY, "deviceType": device_type,
            "value": total, "unit": "kWh", "timestamp": stamp,
        }, previous)
        if not sensors:
            return False
        self._sensors_by_key[CONSUMPTION_LIFETIME_KEY] = sensors
        return True

    def _sensors_changed(self) -> None:
        self._sensor_list = None
        if self._session_ready:
            self._spawn(self._push())

    def _hold_missing(self, key: str, value: Dict[str, Any], now: float) -> bool:
        """Whether to keep the last value of a reading the box drops briefly.

        A reading that had a value keeps it for ``missing_grace`` seconds
        while the box reports it as not available; a timer then marks it
        unavailable unless a valid value came in between.
        """
        if value.get("status", "available") == "available":
            self._end_missing_hold(key)
            return False
        previous = self._sensors_by_key.get(key)
        if not previous or not all(s.get("available", True) for s in previous):
            return False  # no value to hold, or already shown as unavailable
        since = self._missing_since.setdefault(key, now)
        if now - since >= self.missing_grace:
            self._end_missing_hold(key)
            return False
        if key not in self._missing_timers:
            _LOGGER.debug("[Enpal API] %s not available (%s), keeping the last value for %.0f s",
                          key, value.get("status"), self.missing_grace)
            loop = asyncio.get_running_loop()
            self._missing_timers[key] = loop.call_later(
                self.missing_grace - (now - since), self._missing_hold_expired, key)
        return True

    def _end_missing_hold(self, key: str) -> None:
        self._missing_since.pop(key, None)
        timer = self._missing_timers.pop(key, None)
        if timer is not None:
            timer.cancel()

    def _missing_hold_expired(self, key: str) -> None:
        self._missing_timers.pop(key, None)
        if key not in self._missing_since:
            return
        value = self._raw.get(key)
        if value is None or value.get("status", "available") == "available":
            self._missing_since.pop(key, None)
            return
        # Still not available after the grace period: show it.
        self._missing_since.pop(key, None)
        sensors = api_value_to_sensors(value, self._sensors_by_key.get(key))
        if sensors:
            _LOGGER.debug("[Enpal API] %s still not available after %.0f s",
                          key, self.missing_grace)
            self._sensors_by_key[key] = sensors
            self._update_calculated_consumption()
            self._sensors_changed()

    def _on_response(self, message_type: str, message: Dict[str, Any]) -> None:
        entry = self._pending.get(message.get("corrId"))
        if entry is None or entry.future.done():
            _LOGGER.debug("[Enpal API] Unexpected %s (corrId %r)", message_type, message.get("corrId"))
            return
        if message_type != entry.expected_type:
            entry.future.set_exception(
                ProtocolError(f"expected {entry.expected_type}, got {message_type}")
            )
            return
        items_field = _SPLIT_RESPONSES.get(message_type)
        if items_field is None:
            entry.future.set_result(message)
            return
        items = message.get(items_field)
        if isinstance(items, list):
            entry.items.extend(items)
        if message.get("last") is True:
            entry.future.set_result(entry.items)

    def _on_error(self, message: Dict[str, Any]) -> None:
        error = RequestFailed(str(message.get("code", "unknown")), message.get("message"))
        entry = self._pending.get(message.get("corrId"))
        if entry is not None and not entry.future.done():
            entry.future.set_exception(error)
            return
        _LOGGER.warning("[Enpal API] Box reported an error: %s", error)

    async def _push(self) -> None:
        if self._data_callback is None:
            return
        try:
            await self._data_callback({"sensors": self.sensors(), "source": DATA_SOURCE})
        except Exception:  # noqa: BLE001 - never break the session
            _LOGGER.exception("[Enpal API] Push callback failed")
