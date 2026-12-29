"""Entertainment lighting on a shared Ziggurat transport.

Adapted from the Apache-2.0 Zigbee entertainment session, version 0.6.2 (see NOTICE).
Uses discovered endpoints, verifies ownership before writes and streams one colour per lamp.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import statistics
import time
from contextlib import suppress
from dataclasses import dataclass, field

from . import frames as zcl
from .models import LightColor, Target, to_xy
from .transport import Transport, ZigguratError

_LOG = logging.getLogger(__name__)
_FRAME_INTERVAL = 1 / 25
_KEEPALIVE = 1.0
_STREAM_LOSS = 3.0
# Counters must increase even across sessions whose relayed packets overlap.
_counter = itertools.count(1)


class LightsBusyError(RuntimeError):
    """Another entertainment client already owns a selected light."""


@dataclass
class _Light:
    target: Target
    rssi: list[int] = field(default_factory=list)
    level: int = 0
    xy: tuple[int, int] | None = None
    temperature: int | None = None
    gradient: zcl.Gradient | None = None
    balance: int | None = None
    balance_changed: bool = False
    record: bytes | None = None


class Entertainment:
    """Stream packed colour records through the strongest reachable proxy."""

    def __init__(self, transport: Transport, targets: list[Target]) -> None:
        if not targets or len({t.nwk for t in targets}) != len(targets):
            raise ValueError("Entertainment records require distinct network addresses")
        self._client = transport
        self._lights = {t.channel_id: _Light(t) for t in targets}
        self._sender_task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._interval = _FRAME_INTERVAL
        self._last_send = 0.0

    @property
    def is_streaming(self) -> bool:
        return (
            self._client.connected
            and self._sender_task is not None
            and not self._sender_task.done()
        )

    async def _read(
        self, light: _Light, cluster: int, *attributes: int, vendor: bool = False
    ) -> bytes:
        target = light.target
        frame = zcl.read_attributes(
            self._client.next_tsn(),
            list(attributes),
            manufacturer=zcl.VENDOR_MANUFACTURER_CODE if vendor else None,
        )
        reply = await self._client.request(
            target.nwk, target.endpoint, cluster, frame, zcl.ZCL_CMD_READ_ATTRIBUTES_RESPONSE
        )
        if reply is None or reply.status:
            return b""
        light.rssi.append(reply.rssi)
        return reply.payload

    async def _prepare(self, light: _Light) -> None:
        """Read actual lamp state before enabling streaming, including busy status."""
        entity = light.target.entity
        parse = zcl.parse_read_attributes_response
        on = parse(await self._read(light, zcl.CLUSTER_ON_OFF, zcl.ATTR_ON_OFF))
        if on.get(zcl.ATTR_ON_OFF) != 1:
            raise RuntimeError(f"{entity} is off or unavailable")
        state = parse(
            await self._read(
                light,
                zcl.CLUSTER_ENTERTAINMENT,
                zcl.ATTR_ENTERTAINMENT_ACTIVE,
                zcl.ATTR_ENTERTAINMENT_BALANCE,
                vendor=True,
            )
        )
        active = state.get(zcl.ATTR_ENTERTAINMENT_ACTIVE)
        if active is None:
            raise RuntimeError(f"Cannot verify entertainment status for {entity}")
        if active:
            raise LightsBusyError(f"Another client streams to {entity}")
        light.balance = state.get(zcl.ATTR_ENTERTAINMENT_BALANCE)
        level = parse(await self._read(light, zcl.CLUSTER_LEVEL, zcl.ATTR_CURRENT_LEVEL))
        light.level = level.get(zcl.ATTR_CURRENT_LEVEL, 0)
        if not 1 <= light.level <= 254:
            raise RuntimeError(f"Cannot capture level for {entity}")
        color = parse(
            await self._read(
                light,
                zcl.CLUSTER_COLOR,
                zcl.ATTR_COLOR_MODE,
                zcl.ATTR_CURRENT_X,
                zcl.ATTR_CURRENT_Y,
                zcl.ATTR_COLOR_TEMPERATURE,
            )
        )
        if color.get(zcl.ATTR_COLOR_MODE) == zcl.COLOR_MODE_TEMPERATURE:
            light.temperature = color.get(zcl.ATTR_COLOR_TEMPERATURE)
        if zcl.ATTR_CURRENT_X in color and zcl.ATTR_CURRENT_Y in color:
            light.xy = color[zcl.ATTR_CURRENT_X], color[zcl.ATTR_CURRENT_Y]
        if light.xy is None and light.temperature is None:
            raise RuntimeError(f"Cannot capture colour for {entity}")
        raw = await self._read(light, zcl.CLUSTER_VENDOR_STATE, zcl.ATTR_VENDOR_STATE, vendor=True)
        gradient = zcl.parse_read_octet_strings(raw).get(zcl.ATTR_VENDOR_STATE)
        if gradient is not None:
            with suppress(ValueError):
                light.gradient = zcl.parse_gradient(gradient)

    async def _deliver(self, light: _Light, cluster: int, frame: bytes) -> bool:
        target = light.target
        return await self._client.deliver(target.nwk, target.endpoint, cluster, frame, aps_ack=True)

    async def _balance(self, light: _Light, value: int) -> None:
        frame = zcl.write_attribute_uint8(
            self._client.next_tsn(),
            zcl.ATTR_ENTERTAINMENT_BALANCE,
            value,
            manufacturer=zcl.VENDOR_MANUFACTURER_CODE,
        )
        if not await self._deliver(light, zcl.CLUSTER_ENTERTAINMENT, frame):
            _LOG.warning("Balance update unconfirmed for %s", light.target.entity)

    async def _reset(self, light: _Light) -> bool:
        frame = zcl.entertainment_reset(self._client.next_tsn(), next(_counter))
        return await self._deliver(light, zcl.CLUSTER_ENTERTAINMENT, frame)

    async def _enable(self, light: _Light) -> bool:
        if light.balance is not None and light.balance != zcl.ENTERTAINMENT_BALANCE_VALUE:
            light.balance_changed = True
            await self._balance(light, zcl.ENTERTAINMENT_BALANCE_VALUE)
        return await self._reset(light)

    async def start(self) -> None:
        if self._sender_task is not None:
            raise RuntimeError("Entertainment sender already started")
        lights = list(self._lights.values())
        # Complete every read before writing to any lamp. Surface a single original error.
        prepared = await asyncio.gather(*(self._prepare(l) for l in lights), return_exceptions=True)
        for result in prepared:
            if isinstance(result, BaseException):
                raise result
        responses = await asyncio.gather(*(self._enable(l) for l in lights), return_exceptions=True)
        candidates = [l for l, ok in zip(lights, responses, strict=True) if ok is True]
        if not candidates:
            raise ZigguratError("No lamp acknowledged the entertainment start")
        proxy = max(candidates, key=lambda l: statistics.fmean(l.rssi)).target
        _LOG.info("Streaming to %d lights through %s", len(lights), proxy.entity)
        self._last_send = time.monotonic()
        self._sender_task = asyncio.create_task(self._sender(proxy))

    def send(self, colors: list[LightColor]) -> None:
        """Keep only the newest record for each selected lamp."""
        if not self.is_streaming:
            return
        now = time.monotonic()
        interval = min(0.1, max(_FRAME_INTERVAL, now - self._last_send))
        self._interval += 0.2 * (interval - self._interval)
        self._last_send = now
        for color in colors:
            light = self._lights.get(color.channel_id)
            if light is not None:
                x, y, level = to_xy(color, vivid=True)
                light.record = zcl.light_record(
                    light.target.nwk, round(level * zcl.MAX_BRIGHTNESS), x, y
                )
                self._wake.set()

    async def _sender(self, proxy: Target) -> None:
        next_tick = 0.0
        failing_since = None
        try:
            while self._client.connected:
                with suppress(TimeoutError):
                    async with asyncio.timeout(_KEEPALIVE):
                        await self._wake.wait()
                await asyncio.sleep(max(0.0, next_tick - time.monotonic()))
                self._wake.clear()
                records = [l.record for l in self._lights.values() if l.record is not None]
                next_tick = time.monotonic() + _FRAME_INTERVAL
                delivered = True
                for index in range(0, len(records), zcl.MAX_RECORDS):
                    frame = zcl.entertainment_frame(
                        self._client.next_tsn(),
                        next(_counter),
                        zcl.smoothing_from_seconds(self._interval),
                        records[index : index + zcl.MAX_RECORDS],
                    )
                    if not await self._client.deliver(
                        proxy.nwk, proxy.endpoint, zcl.CLUSTER_ENTERTAINMENT, frame, aps_ack=False
                    ):
                        delivered = False
                if delivered:
                    failing_since = None
                elif failing_since is None:
                    failing_since = time.monotonic()
                elif time.monotonic() - failing_since >= _STREAM_LOSS:
                    _LOG.warning("Entertainment frames no longer delivered")
                    return
        except Exception:  # noqa: BLE001 - notify owner by terminating this task
            _LOG.exception("Entertainment sender stopped")

    async def _restore(self, light: _Light, started: bool) -> None:
        tsn = self._client.next_tsn
        try:
            if not started:
                return
            for _ in range(3):
                if await self._reset(light):
                    break
            else:
                _LOG.warning("No stop acknowledgement for %s", light.target.entity)
                return
            # Restore in 0.4 seconds, matching the previous streaming driver.
            if light.temperature is not None:
                color = zcl.move_to_color_temperature(tsn(), light.temperature, 4)
            elif light.xy is not None:
                color = zcl.move_to_color(tsn(), *light.xy, 4)
            else:
                return
            await self._deliver(light, zcl.CLUSTER_COLOR, color)
            level = zcl.move_to_level_with_on_off(tsn(), light.level, 4)
            await self._deliver(light, zcl.CLUSTER_LEVEL, level)
            if light.gradient is not None:
                await self._deliver(
                    light, zcl.CLUSTER_VENDOR_STATE, zcl.set_gradient(tsn(), light.gradient, 4)
                )
        finally:
            if light.balance_changed and light.balance is not None:
                await self._balance(light, light.balance)
                light.balance_changed = False

    async def aclose(self) -> None:
        """Stop this sender only. The shared transport belongs to the caller."""
        task, self._sender_task = self._sender_task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if self._client.connected:
            results = await asyncio.gather(
                *(self._restore(light, task is not None) for light in self._lights.values()),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, Exception):
                    _LOG.error("Entertainment restore failed", exc_info=result)
        self._lights.clear()
