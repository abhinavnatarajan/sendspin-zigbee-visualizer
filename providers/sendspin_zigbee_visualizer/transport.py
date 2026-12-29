"""One Ziggurat v2 WebSocket for background unicast and correlated ZCL replies.

Adapted from the Music Assistant Authors' entertainment library 0.6.2,
zigbee/ziggurat.py and zigbee/session.py (Apache-2.0). Modified for shared
multi-endpoint routing, address invalidation and bounded delivery tracking.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import struct
from contextlib import suppress
from dataclasses import dataclass

import aiohttp

from .frames import PROFILE_HOME_AUTOMATION, ZCL_CMD_DEFAULT_RESPONSE, parse_zcl

_LOG = logging.getLogger(__name__)
_SOURCE_ENDPOINT = 1
_BACKGROUND = -2
_SEND_UNICAST = 0x30
_MAX_ID = 0x3FFF
_HEADER = struct.Struct("<BH")
# flags, nwk, eui64, profile, cluster, src_ep, dst_ep, seq, radius, priority, route, size
_SEND = struct.Struct("<BH8sHHBBBBbBH")
# source, destination, flags, group, profile, cluster, src_ep, dst_ep, lqi, rssi, size
_APS = struct.Struct("<HHBHHHBBBbH")
_JOIN = struct.Struct("<H8sHB")


class ZigguratError(ConnectionError):
    """Ziggurat is unavailable or the discovered addresses are no longer valid."""


@dataclass(frozen=True)
class Reply:
    payload: bytes
    rssi: int
    status: int = 0  # Nonzero for a ZCL Default Response error.


@dataclass
class _Send:
    ack: bool
    accepted: asyncio.Future[int | None]
    delivered: asyncio.Future[bool | None]


@dataclass
class _Query:
    kind: int
    command: int
    response: int
    result: asyncio.Future[Reply | None]


def _resolve[T](future: asyncio.Future[T], value: T) -> None:
    if not future.done():
        future.set_result(value)


class Transport:
    """Connect once per group. All commands specify the discovered destination endpoint."""

    def __init__(self, url: str):
        self._url = url
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._tsn = itertools.count()
        self._ids = itertools.cycle(range(1, _MAX_ID + 1))
        self._sends: dict[int, _Send] = {}
        self._queries: dict[tuple[int, int, int, int | None, int], _Query] = {}
        self._watched: dict[int, bytes] = {}
        self._stale = False
        self.connected = False

    def watch(self, nwk: int, ieee: str) -> None:
        """Invalidate this session if a watched address changes or is reused."""
        self._watched[nwk] = bytes.fromhex(ieee.replace(":", ""))[::-1]

    def next_tsn(self) -> int:
        return next(self._tsn) & 0xFF

    async def connect(self) -> None:
        if self.connected:
            return
        if self._stale:
            raise ZigguratError("Rediscover Zigbee addresses before reconnecting")
        await self.close()
        self._session = aiohttp.ClientSession()
        try:
            async with asyncio.timeout(5):
                ws = self._ws = await self._session.ws_connect(self._url)
                hello = await ws.receive()
                if hello.type != aiohttp.WSMsgType.BINARY or len(hello.data) < 5:
                    raise ZigguratError("Missing Ziggurat Hello")
                command, word = _HEADER.unpack_from(hello.data)
                if command != 0 or word & 3 != 3 or hello.data[3] != 2:
                    raise ZigguratError("Expected Ziggurat protocol v2 Hello")
                if not hello.data[4] & 1:
                    raise ZigguratError("Zigbee stack not configured")
                self.connected = True
                self._reader = asyncio.create_task(self._read(ws))
        except BaseException:
            await self.close()
            raise

    def _disconnect(self) -> None:
        self.connected = False
        for send in self._sends.values():
            _resolve(send.accepted, None)
            _resolve(send.delivered, None)
        for query in self._queries.values():
            _resolve(query.result, None)

    async def close(self) -> None:
        self._disconnect()
        if self._reader:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
        if self._ws:
            await self._ws.close()
            self._ws = None
        if self._session:
            await self._session.close()
            self._session = None

    async def deliver(
        self, nwk: int, endpoint: int, cluster: int, asdu: bytes, *, aps_ack: bool
    ) -> bool:
        """Wait for first-hop transmission or end-to-end acknowledgement as requested."""
        if not 1 <= nwk <= 0xFFF7 or not 1 <= endpoint <= 240:
            raise ValueError("Expected a unicast lamp address and application endpoint")
        if not self.connected or self._ws is None:
            raise ZigguratError("Not connected to Ziggurat")
        if len(self._sends) >= _MAX_ID:
            raise ZigguratError("All Ziggurat request IDs are in use")
        rid = next(self._ids)
        while rid in self._sends:
            rid = next(self._ids)
        frame = (
            _HEADER.pack(_SEND_UNICAST, rid << 2)
            + _SEND.pack(
                2 if aps_ack else 0,
                nwk,
                bytes(8),
                PROFILE_HOME_AUTOMATION,
                cluster,
                _SOURCE_ENDPOINT,
                endpoint,
                0,
                30,
                _BACKGROUND,
                0,
                len(asdu),
            )
            + asdu
        )
        loop = asyncio.get_running_loop()
        # Confirmations may arrive before the command response.
        send = self._sends[rid] = _Send(aps_ack, loop.create_future(), loop.create_future())
        try:
            async with asyncio.timeout(5):
                await self._ws.send_bytes(frame)
                status = await send.accepted
            if status is None or status in (0x10, 0x11):
                raise ZigguratError("Ziggurat connection or Zigbee stack unavailable")
            if status:
                _LOG.debug("Ziggurat rejected send to 0x%04x, status 0x%02x", nwk, status)
                return False
            try:
                verdict = await asyncio.wait_for(send.delivered, 3 if aps_ack else 1)
            except TimeoutError:
                return False
            if verdict is None:
                raise ZigguratError("Disconnected during transmission")
            return verdict
        except (TimeoutError, aiohttp.ClientError) as err:
            raise ZigguratError("No response from Ziggurat") from err
        finally:
            self._sends.pop(rid, None)

    async def request(
        self, nwk: int, endpoint: int, cluster: int, asdu: bytes, response: int
    ) -> Reply | None:
        """Correlate an answer with its endpoint, cluster, manufacturer and transaction."""
        header, _ = parse_zcl(asdu)
        key = (nwk, endpoint, cluster, header.manufacturer, header.tsn)
        if key in self._queries:
            raise ValueError("ZCL transaction already pending for this endpoint")
        result = asyncio.get_running_loop().create_future()
        self._queries[key] = _Query(header.frame_control & 3, header.command, response, result)
        try:
            if not await self.deliver(nwk, endpoint, cluster, asdu, aps_ack=False):
                return None
            reply = await asyncio.wait_for(result, 3)
            if reply is None:
                raise ZigguratError("Disconnected while awaiting a lamp response")
            return reply
        except TimeoutError:
            return None
        finally:
            self._queries.pop(key, None)

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.BINARY:
                    continue
                try:
                    self._handle(msg.data)
                except struct.error, IndexError, ValueError:
                    _LOG.debug("Ignoring malformed Ziggurat message")
                if self._stale:
                    _LOG.warning("Zigbee address changed, rediscovery required")
                    break
        except aiohttp.ClientError, OSError:
            _LOG.warning("Ziggurat connection lost")
        finally:
            self._disconnect()

    def _handle(self, frame: bytes) -> None:
        command, word = _HEADER.unpack_from(frame)
        kind, rid = word & 3, word >> 2
        body = frame[_HEADER.size :]
        send = self._sends.get(rid)
        if kind == 1 and command == _SEND_UNICAST and send is not None:
            _resolve(send.accepted, body[0])
        elif kind == 3:
            if command == 0x11 and send is not None:
                # A failed first hop is final. Otherwise wait for APS ACK if requested.
                if body[0] or not send.ack:
                    _resolve(send.delivered, body[0] == 0)
            elif command == 0x12 and send is not None and send.ack:
                _resolve(send.delivered, body[0] == 0)
            elif command == 0x10 and self._queries:
                self._receive_aps(body)
            elif command == 0x20:
                nwk, ieee, _, _ = _JOIN.unpack_from(body)
                if nwk in self._watched or ieee in self._watched.values():
                    self._stale = self._watched.get(nwk) != ieee

    def _receive_aps(self, body: bytes) -> None:
        nwk, _, _, _, profile, cluster, endpoint, dest, _, rssi, size = _APS.unpack_from(body)
        if (
            profile != PROFILE_HOME_AUTOMATION
            or dest != _SOURCE_ENDPOINT
            or len(body) < _APS.size + size
        ):
            return
        header, payload = parse_zcl(body[_APS.size : _APS.size + size])
        query = self._queries.get((nwk, endpoint, cluster, header.manufacturer, header.tsn))
        if query is None or not header.from_server:
            return
        if header.frame_control & 3 == query.kind and header.command == query.response:
            _resolve(query.result, Reply(payload, rssi))
        elif (
            header.frame_control & 3 == 0
            and header.command == ZCL_CMD_DEFAULT_RESPONSE
            and len(payload) >= 2
            and payload[0] == query.command
            and payload[1]
        ):
            _resolve(query.result, Reply(payload, rssi, payload[1]))
