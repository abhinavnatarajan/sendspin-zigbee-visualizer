"""Poll the local companion independently of audio playback and request fresh lamp data."""

import asyncio
import logging

import aiohttp
from yarl import URL

_LOG = logging.getLogger(__name__)


class Companion:
    def __init__(self, url: str, token: str):
        self.url = URL(url)
        if (
            self.url.scheme != "http"
            or self.url.host not in {"127.0.0.1", "::1"}
            or self.url.user is not None
            or self.url.path != "/"
            or self.url.query_string
            or self.url.fragment
        ):
            raise ValueError("Expected a loopback companion URL")
        self._headers = {"Authorization": f"Bearer {token}"}
        self.available = False
        self.ha_connected = False

    async def _get(self, path: str, timeout: float) -> dict:
        async with (
            asyncio.timeout(timeout),
            aiohttp.ClientSession() as client,
            client.get(self.url / path, headers=self._headers, allow_redirects=False) as response,
        ):
            if response.status == 401:
                raise RuntimeError("Companion rejected shared credential")
            if response.status != 200:
                raise ConnectionError("Companion or Home Assistant unavailable")
            body = await response.json()
            if not isinstance(body, dict):
                raise TypeError("Invalid companion response")
            return body

    async def snapshot(self):
        body = await self._get("snapshot", 12)
        return body["devices"], body["states"]

    async def monitor(self, changed: asyncio.Event, interval: float = 10) -> None:
        """A cheap check only. Snapshot requests are reserved for discovery and playback."""
        previous = None
        while True:
            try:
                body = await self._get("health", 2)
                if type(body.get("ha_connected")) is not bool:
                    raise ValueError("Malformed health response")
                state = True, body["ha_connected"]
            except aiohttp.ClientError, OSError, RuntimeError, ValueError, TypeError:
                state = False, False
            if state != previous:
                self.available, self.ha_connected = state
                _LOG.info("Companion available=%s, Home Assistant connected=%s", *state)
                if self.ha_connected:
                    changed.set()
                previous = state
            await asyncio.sleep(interval)
