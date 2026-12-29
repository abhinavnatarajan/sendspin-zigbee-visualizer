"""Resolve Home Assistant light entities and route their frames over a shared Ziggurat connection."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any, ClassVar, Self

from .companion import Companion
from .entertainment import Entertainment
from .frames import (
    CLUSTER_COLOR,
    CLUSTER_ENTERTAINMENT,
    CLUSTER_LEVEL,
    CLUSTER_ON_OFF,
    PROFILE_HOME_AUTOMATION,
    VENDOR_MANUFACTURER_CODE,
)
from .lamp import Lamp
from .models import Target
from .standard import Standard
from .transport import Transport

_LOG = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .models import LightColor


def _number(value: object) -> int:
    """ZHA serialises cluster and endpoint IDs as integers or decimal/hex strings."""
    if type(value) is int:
        return value
    if isinstance(value, str):
        return int(value, 16 if value.lower().startswith("0x") else 10)
    raise ValueError("Missing or invalid Zigbee identifier")


def _vendor(device: dict[str, Any]) -> bool:
    descriptor = (device.get("signature") or {}).get("node_descriptor") or {}
    for src in (descriptor, device):
        if isinstance(src, dict):
            for key in ("manufacturer_code", "manufacturer_id"):
                if src.get(key) is not None:
                    return _number(src[key]) == VENDOR_MANUFACTURER_CODE
    # Older ZHA snapshots may only include the Basic cluster manufacturer string.
    return str(device.get("manufacturer", "")).strip().casefold() in {
        "philips",
        "signify netherlands b.v.",
        "signify netherlands b.v",
        "signify",
    }


def resolve(device: dict[str, Any], entity: str, channel: int) -> tuple[Target, str]:
    """Select the entity's server endpoint. Never guess between independent outputs."""
    mapping = next(e for e in device["entities"] if e.get("entity_id") == entity)
    hint = mapping.get("endpoint_id")
    candidates = []
    for key, info in ((device.get("signature") or {}).get("endpoints") or {}).items():
        ep = _number(key)
        if not 1 <= ep <= 240 or (hint is not None and ep != _number(hint)):
            continue
        if _number(info.get("profile_id", PROFILE_HOME_AUTOMATION)) != PROFILE_HOME_AUTOMATION:
            continue
        clusters = {_number(c) for c in info.get("input_clusters") or []}
        if not {CLUSTER_ON_OFF, CLUSTER_LEVEL, CLUSTER_COLOR} <= clusters:
            continue
        protocol = (
            "entertainment" if CLUSTER_ENTERTAINMENT in clusters and _vendor(device) else "standard"
        )
        candidates.append((ep, protocol))
    if not candidates:
        raise ValueError(f"{entity} needs On/Off, Level and Color Control on one ZHA endpoint")
    if len(candidates) != 1:
        raise ValueError(f"{entity} has ambiguous Zigbee light endpoints")
    endpoint, protocol = candidates[0]
    ieee = str(device.get("ieee", "")).lower()
    nwk = device.get("nwk")
    if isinstance(nwk, str):
        nwk = int(nwk, 16)
    if (
        not re.fullmatch(r"(?:[0-9a-f]{2}:){7}[0-9a-f]{2}", ieee)
        or type(nwk) is not int
        or not 0 < nwk <= 0xFFF7
    ):
        raise ValueError(f"Invalid Zigbee address for {entity}")
    return Target(channel, ieee, nwk, endpoint, entity), protocol


def _lamp(entity: str, state: dict[str, Any]) -> Lamp:
    if state.get("s") == "off":
        return Lamp(level=0)
    if state.get("s") != "on":
        raise RuntimeError(f"Light {entity} is missing or unavailable")
    attrs = state.get("a") or {}
    rgb = attrs.get("rgb_color")
    if not (
        isinstance(rgb, list)
        and len(rgb) == 3
        and all(type(v) is int and 0 <= v <= 255 for v in rgb)
        and any(rgb)
    ):
        rgb = [255, 255, 255]
    level = attrs.get("brightness")
    if type(level) is not int or not 0 <= level <= 255:
        level = 128
    return Lamp.capture((rgb[0], rgb[1], rgb[2]), level)


class Lights:
    """Own the selected lamps for one playback interval, restoring them on exit."""

    # Cover concurrent starts in this event loop before lamps report active streaming.
    _claimed: ClassVar[set[str]] = set()

    def __init__(self, companion: Companion, ziggurat_url: str, entities: list[str]) -> None:
        self._companion = companion
        if any(not re.fullmatch(r"light\.[a-z0-9_]+", e) for e in entities):
            raise ValueError("Invalid Home Assistant light entity")
        if len(set(entities)) != len(entities):
            raise ValueError("Each lamp may only be selected once")
        self._entities = list(entities)
        self._ziggurat_url = ziggurat_url
        self._stack = AsyncExitStack()
        self._sessions: list[tuple[Standard | Entertainment, set[int]]] = []
        self.routes: dict[str, dict[str, str | int]] = {}
        self._owned: set[str] = set()
        self._entered = False
        self.lamps: dict[int, Lamp] = {}

    async def options(self) -> dict[str, tuple[str, str]]:
        """Map eligible entity IDs to a display label and physical device without radio writes."""
        devices, states = await self._companion.snapshot()
        options = {}
        for device in devices:
            for mapping in device.get("entities") or []:
                entity = mapping.get("entity_id")
                if not isinstance(entity, str) or not re.fullmatch(r"light\.[a-z0-9_]+", entity):
                    continue
                state = states.get(entity)
                if not state:
                    continue
                try:
                    target, protocol = resolve(device, entity, 0)
                except ValueError, TypeError, KeyError:
                    continue
                attrs = state.get("a") or {}
                modes = attrs.get("supported_color_modes")
                if modes and not set(modes).intersection({"xy", "hs", "rgb", "rgbw", "rgbww"}):
                    continue
                name = attrs.get("friendly_name") or entity
                label = f"{name} ({protocol}, endpoint {target.endpoint})"
                options[entity] = label, target.ieee
        return dict(sorted(options.items(), key=lambda item: item[1][0].casefold()))

    async def discover(self) -> list[tuple[Target, str, Lamp]]:
        """Resolve selected lamps at playback start."""
        if not self._entities:
            return []
        devices, states = await self._companion.snapshot()
        by_entity = {
            e["entity_id"]: device
            for device in devices
            for e in device.get("entities") or []
            if e.get("entity_id") in self._entities
        }
        result = []
        for channel, entity in enumerate(self._entities):
            if entity not in by_entity:
                raise ValueError(f"{entity} does not belong to a ZHA device")
            target, protocol = resolve(by_entity[entity], entity, channel)
            result.append((target, protocol, _lamp(entity, states.get(entity, {}))))
        return result

    async def __aenter__(self) -> Self:
        if self._entered:
            raise RuntimeError("This lighting session is already in use")
        self._entered = True
        try:
            groups: dict[str, list[Target]] = {"standard": [], "entertainment": []}
            for target, protocol, lamp in await self.discover():
                self.lamps[target.channel_id] = lamp
                self.routes[target.entity] = {
                    "endpoint": target.endpoint,
                    "backend": protocol if lamp.level else "off",
                }
                if lamp.level:
                    groups[protocol].append(target)
            active = groups["standard"] + groups["entertainment"]
            if not active:
                return self
            addresses = {t.ieee for t in active}
            if len(addresses) != len(active) or addresses & self._claimed:
                raise RuntimeError("A selected lamp is already in use")
            if len({t.nwk for t in active}) != len(active):
                raise RuntimeError("Conflicting Zigbee network addresses")
            self._claimed.update(addresses)
            self._owned = addresses
            transport = Transport(self._ziggurat_url)
            self._stack.push_async_callback(transport.close)
            for t in active:
                transport.watch(t.nwk, t.ieee)
            await transport.connect()
            for protocol, backend in (("standard", Standard), ("entertainment", Entertainment)):
                if targets := groups[protocol]:
                    session = backend(transport, targets)
                    self._stack.push_async_callback(session.aclose)
                    await session.start()
                    self._sessions.append((session, {t.channel_id for t in targets}))
            _LOG.info("Zigbee lamp routing %s", self.routes)
            return self
        except BaseException:
            await self._close()
            raise

    def send(self, colors: Sequence[LightColor]) -> None:
        if not self._entered:
            raise RuntimeError("No active lighting session")
        if any(not session.is_streaming for session, _ in self._sessions):
            raise ConnectionError("Ziggurat stream lost")
        for session, channels in self._sessions:
            session.send([c for c in colors if c.channel_id in channels])

    async def _close(self) -> None:
        # Restore both groups before closing their shared connection, even on cancellation.
        try:
            task = asyncio.create_task(self._stack.aclose())
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
        finally:
            self._claimed.difference_update(self._owned)
            self._owned.clear()
            self.lamps.clear()
            self.routes.clear()
            self._sessions.clear()
            self._entered = False

    async def __aexit__(self, *_: object) -> None:
        await self._close()
