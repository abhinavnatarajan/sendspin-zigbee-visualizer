"""Shared settings schema, local persistence and the Music Assistant adapter API."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from aiohttp import ClientError, web

from .lamp import LampVariation


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    description: str
    default: int
    max: int
    min: int = 0


FIELDS = (
    Field(
        "angle",
        "Colour angle variation (±°)",
        "Rotation around the captured colour angle in OKLCH.",
        15,
        180,
    ),
    Field(
        "lightness",
        "Lightness variation (± points)",
        "Tint variation before setting the output brightness.",
        0,
        100,
    ),
    Field(
        "chroma",
        "Chroma variation (±%)",
        "Relative to the starting chroma. Neutral white stays neutral.",
        0,
        100,
    ),
    Field(
        "brightness",
        "Brightness variation (± points)",
        "At 30% with 10 points of variation the range is 20–40% before master scaling.",
        10,
        100,
    ),
    Field(
        "master",
        "Master brightness (%)",
        "Set to 100 to keep the original brightness centre.",
        100,
        100,
    ),
    Field(
        "latency_ms",
        "Light output lead (ms)",
        "Send frames early to compensate for lighting delay. Large values need sufficient Sendspin buffering.",
        20,
        3000,
    ),
)
LIMITS = {f.key: f for f in FIELDS}


type Values = dict[str, int | list[str]]


def _validate(data: object) -> Values:
    if not isinstance(data, dict):
        raise TypeError("Expected an object")
    for key, value in data.items():
        if key == "lights":
            if (
                not isinstance(value, list)
                or any(
                    not isinstance(v, str) or not re.fullmatch(r"light\.[a-z0-9_]+", v)
                    for v in value
                )
                or len(set(value)) != len(value)
            ):
                raise ValueError("Invalid light selection")
            continue
        field = LIMITS.get(key)
        if field is None or type(value) is not int or not field.min <= value <= field.max:
            raise ValueError("Unknown field or invalid integer range")
    return data


def _save(path: Path, data: Values) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as tmp:
        try:
            json.dump(data, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


class Settings:
    def __init__(self, path: Path):
        self.path = path
        self._lock = asyncio.Lock()
        values: Values = {f.key: f.default for f in FIELDS}
        values["lights"] = []
        if path.exists():
            values.update(_validate(json.loads(path.read_text())))
        self._apply(values)

    def _apply(self, values: Values) -> None:
        self.values = values
        self.lights = tuple(values["lights"])
        self.variation = LampVariation(
            **{k: values[k] for k in ("angle", "lightness", "chroma", "brightness")}
        )
        self.master = values["master"] / 100
        self.lead = values["latency_ms"] * 1000

    async def patch(self, data: object) -> None:
        async with self._lock:
            new = self.values | _validate(data)
            if new != self.values:
                await asyncio.to_thread(_save, self.path, new)
                self._apply(new)


def application(
    settings: Settings,
    token: str,
    status,
    discover=None,
    selection_changed=None,
    *,
    pairing_code=None,
) -> web.Application:
    """Bind only on loopback. Never serve browser content or expose credentials."""
    if len(token) < 32 or not token.isascii():
        raise ValueError("Use a random settings token of at least 32 ASCII characters")
    app = web.Application(client_max_size=4096)

    last_options = {}

    async def handle(request: web.Request) -> web.Response:
        nonlocal last_options
        provided = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(provided, f"Bearer {token}".encode()):
            raise web.HTTPUnauthorized()
        if request.path == "/pairing-code":
            return web.json_response(
                {"code": pairing_code() if pairing_code else None},
                headers={"Cache-Control": "no-store"},
            )
        if request.path == "/status":
            return web.json_response(status())
        changes = {}
        if request.method == "PATCH":
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
            try:
                changes = _validate(await request.json())
            except (TypeError, ValueError) as exc:
                raise web.HTTPBadRequest(text="Invalid settings") from exc
        options = last_options
        message = "Waiting for the Music Assistant companion."
        if discover and (request.method == "GET" or changes.get("lights")):
            try:
                async with asyncio.timeout(3):
                    options = await discover()
                last_options = options
                message = "No eligible ZHA colour lights found."
            except ClientError, OSError, RuntimeError, ValueError, KeyError, TypeError:
                options = {}
                message = "Light discovery failed. Check the companion and Home Assistant, then reopen settings."
        if "lights" in changes:
            selected = changes["lights"]
            if discover is None or any(e not in options for e in selected):
                raise web.HTTPBadRequest(text="Unknown or unavailable light")
            if len({options[e][1] for e in selected}) != len(selected):
                raise web.HTTPBadRequest(text="Select one entity per physical light")
        if changes:
            old = settings.lights
            await settings.patch(changes)
            if selection_changed and settings.lights != old:
                selection_changed()
        labels = {entity: item[0] for entity, item in options.items()}
        for entity in settings.lights:
            labels.setdefault(entity, f"{entity} (unavailable)")
        return web.json_response(
            {
                "fields": [asdict(f) for f in FIELDS],
                "values": settings.values,
                "light_options": labels if discover else {},
                "light_notice": message if not options else "",
            }
        )

    app.router.add_get("/settings", handle)
    app.router.add_patch("/settings", handle)
    app.router.add_get("/status", handle)
    app.router.add_post("/pairing-code", handle)
    return app
