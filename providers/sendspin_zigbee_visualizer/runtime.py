"""Serialize stream transitions and preserve lamp ownership across seeks."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from aiosendspin.models.visualizer import VisualizerFrame

from .renderer import Renderer
from .settings import Settings

_LOG = logging.getLogger(__name__)


class Engine:
    def __init__(self, settings: Settings, output: Callable):
        self.settings = settings
        self.output = output
        self.renderer = Renderer(settings)
        self.now_us = lambda: time.monotonic_ns() // 1000
        self.changed = asyncio.Event()
        self.active = False
        self.tick = asyncio.Event()
        self.streaming = False
        self.routes = {}
        self.generation = 0
        self.error: str | None = None
        self.counts = {"spectrum": 0, "peak": 0, "beat": 0, "rendered": 0}
        self.first_us: int | None = None
        self.latest_us: int | None = None

    def reselect(self) -> None:
        """Exit the old output context before acquiring the new selection."""
        self.generation += 1
        self.renderer.bands.clear()
        self.changed.set()
        self.tick.set()
        self.error = None

    def clock(self, now_us: Callable[[], int]) -> None:
        self.now_us = now_us

    def start(self) -> None:
        self.clear()
        self.active = True
        self.generation += 1
        self.error = None
        self.counts = dict.fromkeys(self.counts, 0)
        self.changed.set()
        self.tick.set()

    def clear(self) -> None:
        self.renderer = Renderer(self.settings)
        self.first_us = self.latest_us = None

    def frame(self, frame: VisualizerFrame) -> None:
        if not self.active:
            return
        if frame.spectrum is not None:
            self.counts["spectrum"] += 1
            if self.first_us is None:
                self.first_us = frame.timestamp_us
                self.changed.set()
            self.latest_us = frame.timestamp_us
        if frame.peak_strength is not None:
            self.counts["peak"] += 1
        if frame.is_downbeat is not None:
            self.counts["beat"] += 1
        try:
            self.renderer.queue(frame)
        except BufferError:
            self.error = "Feature queue overflow"
            self.stop()

    def stop(self) -> None:
        self.active = False
        self.generation += 1
        self.clear()
        self.changed.set()
        self.tick.set()
        _LOG.info("Visualizer stopped. Session totals %s", self.counts)

    async def _session(self, generation: int) -> None:
        loop = asyncio.get_running_loop()
        async with self.output() as stream:
            self.error = None
            self.routes = getattr(stream, "routes", {})
            self.streaming = bool(stream.lamps)
            last_data = loop.time()
            while self.active and self.generation == generation:
                await self.tick.wait()
                self.tick.clear()
                if not self.active or self.generation != generation:
                    break
                now = self.now_us() + self.settings.lead
                if self.latest_us is not None and now <= self.latest_us + 2_000_000:
                    last_data = loop.time()
                    if self.first_us is not None and now >= self.first_us:
                        colors = self.renderer.render(now, stream.lamps)
                        if stream.lamps:
                            stream.send(colors)
                            self.counts["rendered"] += 1
                elif loop.time() - last_data > 1:
                    _LOG.info("Spectrum stalled, releasing lamps")
                    self.clear()
                    return

    async def run(self) -> None:
        delay = 1
        while True:
            self.changed.clear()
            if not self.active or self.first_us is None:
                await self.changed.wait()
                delay = 1
                continue
            try:
                generation = self.generation
                await self._session(generation)
                if self.active and self.generation != generation:
                    self.streaming = False
                    self.routes = {}
                    # Let the previous lamps finish their 400 ms restoration transition.
                    await asyncio.sleep(0.45)
            except Exception as exc:  # noqa: BLE001 - release lamps and retry failed sessions
                self.error = type(exc).__name__
                _LOG.warning("Lighting session failed (%s), retrying in %ds", self.error, delay)
                self.streaming = False
                self.routes = {}
                try:
                    await asyncio.wait_for(self.changed.wait(), delay)
                except TimeoutError:
                    delay = min(30, delay * 2)
            finally:
                self.streaming = False
                self.routes = {}
