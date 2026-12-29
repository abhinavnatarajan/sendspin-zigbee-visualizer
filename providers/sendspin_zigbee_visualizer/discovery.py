"""Serve a filtered ZHA snapshot using Music Assistant's Home Assistant provider."""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
from typing import TYPE_CHECKING, Any

from aiohttp import web

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant

_LOG = logging.getLogger(__name__)


def _fields(source: dict[str, Any], *names: str) -> dict[str, Any]:
    """Copy only named scalars and arrays of scalars, never entire HA objects."""
    result = {}
    for name in names:
        value = source.get(name)
        if isinstance(value, (str, int)) or (
            isinstance(value, (list, tuple)) and all(isinstance(v, (str, int)) for v in value)
        ):
            result[name] = value
    return result


def _device(raw: dict[str, Any]) -> dict[str, Any] | None:
    entities = [
        _fields(e, "entity_id", "endpoint_id")
        for e in raw.get("entities") or []
        if re.fullmatch(r"light\.[a-z0-9_]+", str(e.get("entity_id", "")))
    ]
    if not entities:
        return None
    signature = raw.get("signature") or {}
    descriptor = signature.get("node_descriptor")
    device = _fields(raw, "ieee", "nwk", "manufacturer", "manufacturer_code", "manufacturer_id")
    device["entities"] = entities
    device["signature"] = {
        "node_descriptor": _fields(
            descriptor if isinstance(descriptor, dict) else {},
            "manufacturer_code",
            "manufacturer_id",
        ),
        "endpoints": {
            str(key): _fields(endpoint, "profile_id", "input_clusters")
            for key, endpoint in (signature.get("endpoints") or {}).items()
        },
    }
    return device


async def _snapshot(provider: Any) -> dict[str, Any]:
    raw = await provider.hass.send_command("zha/devices")
    devices = [device for item in raw if (device := _device(item))]
    ids = {e["entity_id"] for device in devices for e in device["entities"]}
    states = {}
    if ids:
        for state in await provider.get_states(entity_ids=sorted(ids)):
            if (entity := state.get("entity_id")) in ids:
                states[entity] = {
                    "s": str(state.get("state", "unavailable")),
                    "a": _fields(
                        state.get("attributes") or {},
                        "friendly_name",
                        "supported_color_modes",
                        "brightness",
                        "rgb_color",
                    ),
                }
    return {"devices": devices, "states": states}


def application(mass: MusicAssistant, token: str) -> web.Application:
    """Authenticate both routes and look up the provider again after every reconnect."""
    if not token or not token.isascii() or not token.isprintable():
        raise ValueError("Invalid companion credential")
    authorization = f"Bearer {token}".encode()
    app = web.Application()

    async def handle(request: web.Request) -> web.Response:
        if not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), authorization
        ):
            raise web.HTTPUnauthorized()
        provider = mass.get_provider("hass")
        connected = bool(getattr(getattr(provider, "hass", None), "connected", False))
        if request.path == "/health":
            return web.json_response({"ha_connected": connected})
        if not connected:
            raise web.HTTPServiceUnavailable(text="Home Assistant provider disconnected")
        try:
            async with asyncio.timeout(10):
                snapshot = await _snapshot(provider)
            return web.json_response(snapshot, headers={"Cache-Control": "no-store"})
        except Exception as error:  # noqa: BLE001 - keep upstream errors and credentials private
            _LOG.warning("ZHA discovery failed (%s)", type(error).__name__)
            raise web.HTTPServiceUnavailable(text="ZHA discovery failed") from None

    app.router.add_get("/health", handle)
    app.router.add_get("/snapshot", handle)
    return app
