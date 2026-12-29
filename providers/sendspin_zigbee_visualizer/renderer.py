"""Lamp-only adaptation of Music Assistant 2.11.1 sendspin_lights/analyzer.py.

Apache-2.0. Uses a bounded
timestamp queue and the lamp-palette fork's Smooth envelope and OKLCH motion.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass

from aiosendspin.models.visualizer import VisualizerFrame

from .lamp import Lamp
from .models import LightColor
from .settings import Settings


@dataclass
class Band:
    fast: float = 0
    baseline: float = 0

    def transient(self, energy: float) -> float:
        self.fast += (0.75 if energy > self.fast else 0.10) * (energy - self.fast)
        self.baseline += 0.013 * (energy - self.baseline)
        return min(1.0, max(0.0, self.fast - self.baseline) * 8)


class Renderer:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.pending: list[tuple[int, int, VisualizerFrame]] = []
        self.sequence = itertools.count()
        self.bands: dict[int, Band] = {}
        self.smoothed: list[float] = []
        self.energies: list[float] = []
        self.last_peak = 0
        self.strength = 0.0
        self.beats = 0
        self.onsets = 0
        self.future_beats = 0
        self.last_beat: int | None = None

    def queue(self, frame: VisualizerFrame) -> None:
        # Roles arrive independently, often with a whole beat schedule before spectrum.
        if len(self.pending) >= 16384:
            raise BufferError("Sendspin feature queue limit reached")
        heapq.heappush(self.pending, (frame.timestamp_us, next(self.sequence), frame))
        if frame.is_downbeat is not None:
            self.future_beats += 1

    def clear_beats(self) -> None:
        """Drop the old schedule without dropping queued spectrum and onset frames."""
        self.pending = [item for item in self.pending if item[2].is_downbeat is None]
        heapq.heapify(self.pending)
        self.future_beats = self.beats = 0
        self.last_beat = None

    def clear_from(self, timestamp_us: int) -> None:
        self.pending = [item for item in self.pending if item[0] < timestamp_us]
        heapq.heapify(self.pending)
        self.future_beats = sum(f.is_downbeat is not None for _, _, f in self.pending)

    def _advance(self, now: int) -> None:
        while self.pending and self.pending[0][0] <= now:
            ts, _, frame = heapq.heappop(self.pending)
            if frame.is_downbeat is not None:
                self.future_beats -= 1
                self.beats += 1
                self.last_beat = ts
            if frame.peak_strength is not None and frame.peak_strength >= 64:
                self.strength = min(frame.peak_strength / 255, 1)
                self.last_peak = ts
                self.onsets += 1
            if frame.spectrum is not None:
                values = [min(65535, max(0, x)) / 65535 for x in frame.spectrum]
                if len(values) == len(self.smoothed):
                    values = [a + (b - a) * 0.4 for a, b in zip(self.smoothed, values, strict=True)]
                self.smoothed = values
                self.energies = [math.sqrt(x) if x >= 0.05 else 0 for x in values]

    def render(self, now: int, lamps: dict[int, Lamp]) -> list[LightColor]:
        self._advance(now)
        peak = self.strength * max(0.0, 1 - max(0, now - self.last_peak) / 250_000)
        n = len(lamps)
        usable = min(11, len(self.energies))
        # Smooth advances by 1/8 slot per beat. Use onsets if no beat grid is active.
        grid = self.last_beat is not None and self.future_beats > 0
        step = self.beats - 1 if grid else self.onsets
        position = step / 8 + now / 10_000_000
        result = []
        for index, (channel, lamp) in enumerate(sorted(lamps.items())):
            pulse = peak
            if self.energies:
                lo = index * usable // n
                hi = max(lo + 1, (index + 1) * usable // n)
                bins = self.energies if n == 1 else self.energies[lo:hi]
                transient = self.bands.setdefault(channel, Band()).transient(sum(bins) / len(bins))
                multiplier = min(1.0, 0.60 + 0.25 * transient + 0.30 * peak)
                pulse = (multiplier - 0.60) * 5 - 1
            phase = (position + index / max(1, n - 1)) * math.pi / 2
            rgb = lamp.render(self.settings.variation, phase, pulse, self.settings.master)
            r, g, b = (int(max(0, min(v, 1)) * 65535) for v in rgb)
            result.append(LightColor(channel, r, g, b))
        return result
