"""Session layer of the official local Enpal API.

Everything below the client (enpal_api_client.EnpalLocalApiClient), without
state of its own: the error types, the unencrypted PSK status and
enrolment endpoints, the rate limiter and the Noise channel on top of the
WebSocket session. enpal_api_client re-exports the public names.

The PSK is a secret: it is never logged, not even shortened.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlsplit

import aiohttp
from noise.connection import NoiseConnection

NOISE_SESSION_PROTOCOL = b"Noise_NNpsk0_25519_ChaChaPoly_BLAKE2s"
NOISE_ENROL_PROTOCOL = b"Noise_NN_25519_ChaChaPoly_BLAKE2s"

STATUS_PATH = "/api/psk/status"
ENROL_PATH = "/api/psk/enrol"
SESSION_PATH = "/api/custom/session"

PSK_LENGTH = 32
# Largest plaintext per message: a Noise message holds at most 65535 bytes,
# 16 of which are taken by the authentication tag.
MAX_PLAINTEXT = 65519
# Largest WebSocket message: one Noise message. aiohttp rejects bigger
# frames before buffering them (its default would be 4 MiB). It already
# rejects a message whose size reaches max_msg_size, hence the + 1.
MAX_NOISE_MESSAGE = 65535
_WS_MAX_MSG_SIZE = MAX_NOISE_MESSAGE + 1
# Upper bound of the enrolment window in seconds.
MAX_ENROL_WINDOW = 600
# WebSocket close code of the box for a handshake with a wrong PSK.
CLOSE_CODE_PSK_REJECTED = 4001
# Interval of the client's WebSocket ping in seconds.
DEFAULT_HEARTBEAT = 30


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
            ws = await session.ws_connect(
                url, autoping=True, max_msg_size=_WS_MAX_MSG_SIZE)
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
            ws = await session.ws_connect(
                url, heartbeat=heartbeat, autoping=True, max_msg_size=_WS_MAX_MSG_SIZE)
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
