"""Paced standard ZCL lighting commands for independently addressed XY lamps."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import frames as zcl
from .models import to_xy

if TYPE_CHECKING:
    from .models import LightColor, Target
    from .transport import Transport

_LOG = logging.getLogger(__name__)
_COLOR_CAPABILITIES = 0x400A
_XY_SUPPORTED = 1 << 3
_INTERVAL = 1 / 12  # One shared packet budget across all standard lamps.
_XY_THRESHOLD = 128  # About 0.002 in CIE xy.
_TRANSITION = 1  # Tenths of a second.
_RESTORE_TRANSITION = 4


@dataclass(frozen=True, slots=True)
class _State:
    level: int
    xy: tuple[int, int] | None
    temperature: int | None = None

    @classmethod
    def from_frame(cls, color: LightColor) -> _State:
        x, y, brightness = to_xy(color)
        # Keep the last colour when the renderer reaches black. Level 0 can turn lamps off.
        xy = (round(x * 65536), round(y * 65536)) if brightness > 0 else None
        return cls(max(1, round(brightness * 254)), xy)


@dataclass(slots=True)
class _Lamp:
    target: Target
    original: _State
    current_level: int
    current_xy: tuple[int, int] | None
    desired: _State | None = None
    changed_level: bool = False
    changed_color: bool = False

    def pending(self, cluster: int) -> bool:
        state = self.desired
        if state is None:
            return False
        if cluster == zcl.CLUSTER_LEVEL:
            return self.current_level != state.level
        if state.xy is None:
            return False
        return self.current_xy is None or any(
            abs(a - b) >= _XY_THRESHOLD for a, b in zip(state.xy, self.current_xy, strict=True)
        )


class Standard:
    """Share the open transport, sending the newest level and colour in round-robin order."""

    def __init__(self, transport: Transport, targets: list[Target]) -> None:
        self._transport = transport
        self._targets = targets
        self._lamps: dict[int, _Lamp] = {}
        self._slots: deque[tuple[_Lamp, int]] = deque()
        self._wake = asyncio.Event()
        self._sender: asyncio.Task[None] | None = None

    @property
    def is_streaming(self) -> bool:
        return self._transport.connected and self._sender is not None and not self._sender.done()

    async def _read(self, target: Target, cluster: int, *attrs: int) -> dict[int, int]:
        reply = await self._transport.request(
            target.nwk,
            target.endpoint,
            cluster,
            zcl.read_attributes(self._transport.next_tsn(), attrs),
            zcl.ZCL_CMD_READ_ATTRIBUTES_RESPONSE,
        )
        if reply is None or reply.status:
            raise ConnectionError(f"No attribute response from {target.entity} on 0x{cluster:04X}")
        return zcl.parse_read_attributes_response(reply.payload)

    async def _snapshot(self, target: Target) -> _State | None:
        power = await self._read(target, zcl.CLUSTER_ON_OFF, zcl.ATTR_ON_OFF)
        if power.get(zcl.ATTR_ON_OFF) == 0:
            return None  # The lamp may have been turned off since HA's last state report.
        if power.get(zcl.ATTR_ON_OFF) != 1:
            raise ValueError(f"Unknown power state for {target.entity}")
        levels = await self._read(target, zcl.CLUSTER_LEVEL, zcl.ATTR_CURRENT_LEVEL)
        level = levels.get(zcl.ATTR_CURRENT_LEVEL, -1)
        if not 1 <= level <= 254:
            raise ValueError(f"Unknown level for {target.entity}")
        attrs = await self._read(
            target,
            zcl.CLUSTER_COLOR,
            _COLOR_CAPABILITIES,
            zcl.ATTR_COLOR_MODE,
            zcl.ATTR_CURRENT_X,
            zcl.ATTR_CURRENT_Y,
            zcl.ATTR_COLOR_TEMPERATURE,
        )
        capabilities = attrs.get(_COLOR_CAPABILITIES, 0)
        if capabilities == 0xFFFF or not capabilities & _XY_SUPPORTED:
            raise ValueError(f"{target.entity} does not report XY support")
        mode = attrs.get(zcl.ATTR_COLOR_MODE)
        if mode == zcl.COLOR_MODE_TEMPERATURE:
            mireds = attrs.get(zcl.ATTR_COLOR_TEMPERATURE, 0)
            if 0 < mireds < 0xFFFF:
                return _State(level, None, mireds)
        x = attrs.get(zcl.ATTR_CURRENT_X, -1)
        y = attrs.get(zcl.ATTR_CURRENT_Y, -1)
        if mode in (0, 1) and 0 <= x <= 0xFEFF and 0 < y <= 0xFEFF:
            return _State(level, (x, y))
        raise ValueError(f"Cannot restore the initial colour of {target.entity}")

    async def start(self) -> None:
        if self._sender is not None:
            raise RuntimeError("Standard lighting session already started")
        # Finish all reads before the first write. No partial changes if validation fails.
        for target in self._targets:
            initial = await self._snapshot(target)
            if initial is None:
                continue
            lamp = _Lamp(target, initial, initial.level, initial.xy)
            self._lamps[target.channel_id] = lamp
            self._slots.extend(((lamp, zcl.CLUSTER_LEVEL), (lamp, zcl.CLUSTER_COLOR)))
        self._sender = asyncio.create_task(self._run())

    def send(self, colors: list[LightColor]) -> None:
        for color in colors:
            if lamp := self._lamps.get(color.channel_id):
                lamp.desired = _State.from_frame(color)
                self._wake.set()

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        ready = 0.0
        try:
            while self._transport.connected:
                await self._wake.wait()
                await asyncio.sleep(max(0.0, ready - loop.time()))
                for _ in range(len(self._slots)):
                    lamp, cluster = self._slots[0]
                    self._slots.rotate(-1)
                    if lamp.pending(cluster):
                        ready = loop.time() + _INTERVAL
                        await self._write(lamp, cluster)
                        break
                else:
                    self._wake.clear()
        except OSError:
            # The session owner observes is_streaming=False, restores and reconnects.
            _LOG.exception("Standard Zigbee sender stopped")

    async def _write(self, lamp: _Lamp, cluster: int) -> None:
        state = lamp.desired
        assert state is not None
        tsn = self._transport.next_tsn()
        if cluster == zcl.CLUSTER_LEVEL:
            asdu = zcl.move_to_level(tsn, state.level, _TRANSITION)
            lamp.changed_level = True
        else:
            assert state.xy is not None
            asdu = zcl.move_to_color(tsn, *state.xy, _TRANSITION)
            lamp.changed_color = True
        target = lamp.target
        if not await self._transport.deliver(
            target.nwk, target.endpoint, cluster, asdu, aps_ack=False
        ):
            raise ConnectionError(f"Delivery failed for {target.entity}")
        if cluster == zcl.CLUSTER_LEVEL:
            lamp.current_level = state.level
        else:
            lamp.current_xy = state.xy

    async def _restore(self, target: Target, cluster: int, asdu: bytes) -> None:
        try:
            if await self._transport.deliver(
                target.nwk, target.endpoint, cluster, asdu, aps_ack=True
            ):
                return
        except OSError:
            _LOG.exception("Restore failed for %s on 0x%04X", target.entity, cluster)
            return
        _LOG.warning("Restore unacknowledged for %s on 0x%04X", target.entity, cluster)

    async def aclose(self) -> None:
        if self._sender is not None:
            self._sender.cancel()
            with suppress(asyncio.CancelledError):
                await self._sender
            self._sender = None
        for lamp in self._lamps.values():
            initial = lamp.original
            if lamp.changed_color:
                tsn = self._transport.next_tsn()
                if initial.temperature is not None:
                    asdu = zcl.move_to_color_temperature(
                        tsn, initial.temperature, _RESTORE_TRANSITION
                    )
                else:
                    assert initial.xy is not None
                    asdu = zcl.move_to_color(tsn, *initial.xy, _RESTORE_TRANSITION)
                await self._restore(lamp.target, zcl.CLUSTER_COLOR, asdu)
            if lamp.changed_level:
                asdu = zcl.move_to_level(
                    self._transport.next_tsn(), initial.level, _RESTORE_TRANSITION
                )
                await self._restore(lamp.target, zcl.CLUSTER_LEVEL, asdu)
        self._lamps.clear()
        self._slots.clear()
        self._wake.clear()
