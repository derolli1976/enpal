#
# Mock of the Enpal Box for the Enpal API tests.
#
# An aiohttp test server that speaks the protocol as the client expects it:
# PSK status endpoint, enrolment (Noise NN), encrypted session (Noise
# NNpsk0) with value stream, split responses, wallbox requests, PSK renewal
# and a rate limit. Written from scratch for these tests; behaviour that is
# not specified (e.g. what happens on a rate-limit violation) is an
# assumption and marked as such.
#

import asyncio
import json
import os
import re
import time
from collections import deque
from typing import Any, Dict, List, Optional

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
from noise.connection import NoiseConnection

NN = b"Noise_NN_25519_ChaChaPoly_BLAKE2s"
NNPSK0 = b"Noise_NNpsk0_25519_ChaChaPoly_BLAKE2s"
KEY_PATTERN = re.compile(r"^[A-Z][a-zA-Z0-9.]*$")

# Assumption: the box closes a session that exceeds the rate limit with
# WebSocket close code 1008 (policy violation).
RATE_LIMIT_CLOSE_CODE = 1008


def make_value(key, value, unit=None, device_type=None, status="available",
               timestamp="2026-03-01T10:00:00.000Z"):
    entry: Dict[str, Any] = {"status": status, "key": key}
    if device_type:
        entry["deviceType"] = device_type
    if status == "available":
        entry["value"] = value
        if unit:
            entry["unit"] = unit
        entry["timestamp"] = timestamp
    else:
        entry["reason"] = "Mock reason."
    return entry


class _Session:
    def __init__(self, ws: web.WebSocketResponse, noise: NoiseConnection):
        self.ws = ws
        self.noise = noise
        self.streaming = False
        self.lock = asyncio.Lock()

    async def send(self, message: Dict[str, Any]) -> None:
        async with self.lock:
            if self.ws.closed:
                return
            data = json.dumps(message).encode("utf-8")
            await self.ws.send_bytes(bytes(self.noise.encrypt(data)))


class MockEnpalBox:
    """In-process Enpal Box for the tests."""

    def __init__(self, values: Optional[List[Dict[str, Any]]] = None,
                 psk: Optional[bytes] = None, enrol_window: int = 0,
                 chunk_size: int = 50, rate_limit: int = 4, rate_period: float = 1.0):
        self.values: Dict[str, Dict[str, Any]] = {v["key"]: v for v in (values or [])}
        self.psk = psk
        self.enrol_window = enrol_window
        self.chunk_size = chunk_size
        self.rate_limit = rate_limit
        self.rate_period = rate_period
        self.charge_mode = "solar"
        self.wallbox_error: Optional[Dict[str, Any]] = None
        self.reflect_wallbox_changes = True
        self.renew_fails = False
        self.ignore_types: set = set()
        self.received: List[Dict[str, Any]] = []
        self.sessions: set = set()
        self.session_count = 0
        self.rate_limit_closes = 0
        self._server: Optional[TestServer] = None

    # -- lifecycle --------------------------------------------------------

    async def start(self, port: Optional[int] = None, setup_app=None,
                    host: str = "127.0.0.1") -> "MockEnpalBox":
        """Start the server; ``setup_app(app)`` may add routes (e.g. test controls)."""
        app = web.Application()
        app.router.add_get("/api/psk/status", self._status)
        app.router.add_get("/api/psk/enrol", self._enrol)
        app.router.add_get("/api/custom/session", self._session)
        app.router.add_get("/deviceMessages", self._device_messages)
        if setup_app is not None:
            setup_app(app)
        self._server = TestServer(app, host=host, port=port) if port else TestServer(app, host=host)
        await self._server.start_server()
        return self

    async def close(self) -> None:
        await self.drop_sessions()
        if self._server is not None:
            await self._server.close()

    @property
    def host(self) -> str:
        assert self._server is not None
        return f"{self._server.host}:{self._server.port}"

    @property
    def url(self) -> str:
        return f"http://{self.host}"

    async def __aenter__(self):
        return await self.start()

    async def __aexit__(self, *exc):
        await self.close()

    # -- test controls ----------------------------------------------------

    async def push(self, values: List[Dict[str, Any]]) -> None:
        """Update values and stream them to all sessions with the stream on."""
        for value in values:
            self.values[value["key"]] = value
        for session in list(self.sessions):
            if session.streaming:
                for chunk in self._chunks(values):
                    await session.send({"type": "values", "values": chunk})

    async def drop_sessions(self) -> None:
        for session in list(self.sessions):
            await session.ws.close()
        self.sessions.clear()

    # -- endpoints --------------------------------------------------------

    async def _device_messages(self, request):
        return web.Response(text='<html><h1 class="m-3">Device Messages</h1></html>',
                            content_type="text/html")

    async def _status(self, request):
        return web.Response(text=str(max(0, self.enrol_window)))

    async def _enrol(self, request):
        if self.enrol_window <= 0:
            return web.Response(status=404)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        noise = NoiseConnection.from_name(NN)
        noise.set_as_responder()
        noise.start_handshake()
        msg = await ws.receive()
        if msg.type == WSMsgType.BINARY:
            noise.read_message(bytes(msg.data))
            psk = os.urandom(32)
            self.psk = psk
            await ws.send_bytes(bytes(noise.write_message(psk)))
            # The endpoint is disabled once a key has been handed out.
            self.enrol_window = 0
        await ws.close()
        return ws

    async def _session(self, request):
        if self.psk is None:
            return web.Response(status=404)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        noise = NoiseConnection.from_name(NNPSK0)
        noise.set_psks(self.psk)
        noise.set_as_responder()
        noise.start_handshake()
        msg = await ws.receive()
        if msg.type != WSMsgType.BINARY:
            await ws.close()
            return ws
        try:
            noise.read_message(bytes(msg.data))
        except Exception:  # wrong PSK: the box just drops the connection
            await ws.close()
            return ws
        await ws.send_bytes(bytes(noise.write_message()))

        session = _Session(ws, noise)
        self.sessions.add(session)
        self.session_count += 1
        times: deque = deque()
        try:
            async for msg in ws:
                if msg.type != WSMsgType.BINARY:
                    continue
                now = time.monotonic()
                times.append(now)
                while times and now - times[0] >= self.rate_period:
                    times.popleft()
                if len(times) > self.rate_limit:
                    self.rate_limit_closes += 1
                    await ws.close(code=RATE_LIMIT_CLOSE_CODE)
                    break
                try:
                    message = json.loads(bytes(noise.decrypt(bytes(msg.data))))
                except Exception:
                    await ws.close()
                    break
                self.received.append(message)
                await self._handle(session, message)
        finally:
            self.sessions.discard(session)
        return ws

    # -- protocol ---------------------------------------------------------

    def _chunks(self, items):
        size = max(1, self.chunk_size)
        return [items[i:i + size] for i in range(0, len(items), size)] or [[]]

    async def _handle(self, session: _Session, message: Dict[str, Any]) -> None:
        kind = message.get("type")
        corr = message.get("corrId")
        if kind in self.ignore_types:
            return
        if kind == "startValueStream":
            session.streaming = True
            for chunk in self._chunks(list(self.values.values())):
                if chunk:
                    await session.send({"type": "values", "values": chunk})
        elif kind == "stopValueStream":
            session.streaming = False
        elif kind == "allValueKeysRequest":
            keys = []
            for value in self.values.values():
                info = {"key": value["key"]}
                if value.get("deviceType"):
                    info["deviceType"] = value["deviceType"]
                keys.append(info)
            await self._send_split(session, "allValueKeysResponse", corr, "keys", keys)
        elif kind == "valuesRequest":
            keys = message.get("keys")
            if not isinstance(keys, list) or not all(
                isinstance(k, str) and KEY_PATTERN.match(k) for k in keys
            ):
                await session.send({"type": "error", "corrId": corr,
                                    "code": "invalidMessage", "message": "Invalid key."})
                return
            results = [self.values.get(k) or {"status": "unknown", "key": k,
                                              "reason": "Unknown key."} for k in keys]
            await self._send_split(session, "valuesResponse", corr, "results", results)
        elif kind == "chargeModeRequest":
            if self.wallbox_error:
                await session.send({"type": "chargeModeResponse", "corrId": corr,
                                    "error": self.wallbox_error})
            else:
                await session.send({"type": "chargeModeResponse", "corrId": corr,
                                    "chargeMode": self.charge_mode})
        elif kind == "setChargeModeRequest":
            await self._wallbox_action(session, "setChargeModeResponse", corr,
                                       mode=message.get("chargeMode"))
        elif kind == "startChargingRequest":
            await self._wallbox_action(session, "startChargingResponse", corr, status="Charging")
        elif kind == "stopChargingRequest":
            await self._wallbox_action(session, "stopChargingResponse", corr, status="Finishing")
        elif kind == "renewPskRequest":
            if self.renew_fails:
                await session.send({"type": "error", "corrId": corr, "code": "internalError",
                                    "message": "Could not persist."})
                return
            new_psk = os.urandom(32)
            self.psk = new_psk
            await session.send({"type": "renewPskResponse", "corrId": corr,
                                "psk": new_psk.hex()})
            await self.drop_sessions()
        else:
            await session.send({"type": "error", "corrId": corr,
                                "code": "unknownMessageType", "message": "Unknown type."})

    async def _send_split(self, session, kind, corr, field, items):
        chunks = self._chunks(items)
        for index, chunk in enumerate(chunks):
            await session.send({"type": kind, "corrId": corr, field: chunk,
                                "last": index == len(chunks) - 1})

    async def _wallbox_action(self, session, kind, corr, mode=None, status=None):
        if self.wallbox_error:
            await session.send({"type": kind, "corrId": corr, "error": self.wallbox_error})
            return
        await session.send({"type": kind, "corrId": corr})
        if not self.reflect_wallbox_changes:
            return
        if mode:
            self.charge_mode = mode
            await self.push([make_value("Mode.Charge.Connector.1", mode.capitalize(),
                                        device_type="wallbox")])
        if status:
            await self.push([make_value("Status.Wallbox.Connector.1", status,
                                        device_type="wallbox")])
