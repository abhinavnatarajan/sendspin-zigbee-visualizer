"""Lamp-only adaptation of Music Assistant 2.11.1 sendspin_lights/analyzer.py.

Apache-2.0. Uses a bounded
timestamp queue and the lamp-palette fork's Smooth envelope and OKLCH motion.
"""

from __future__ import annotations

import heapq
import itertools
import math
from dataclasses import dataclass, field

from aiosendspin.models.visualizer import VisualizerFrame

from .lamp import Lamp
from .models import LightColor
from .settings import DEFAULT_CURVE, Settings

_DEFAULT_BEAT_US = 500_000


def _exponential(t: float, rate: float) -> float:
    """Normalise the exponential to hit both endpoints within the selected duration."""
    return 1 - math.expm1(rate * t) / math.expm1(rate)


def _remaining(t: float, curve: str) -> float:
    """Return the fraction of the brightness excursion left at release progress t."""
    if curve == "accelerating":
        return _exponential(t, 2.0)
    if curve == "exponential":
        return _exponential(t, -2.0)
    if curve == "linear":
        return 1 - t
    if curve == "two_stage":
        # Blend a fast recovery with a slower tail, like a dual-time-constant detector.
        return 0.5 * _exponential(t, -10.0) + 0.5 * _exponential(t, -1.0)
    if curve == "smooth":
        return 1 - t * t * (3 - 2 * t)
    raise ValueError(f"Unknown release curve {curve!r}")


@dataclass
class Envelope:
    """A lamp's brightness excursion above its quiet level, in the range 0..2."""

    start_us: int = 0
    initial: float = 0
    target: float = 0
    attack_us: int = 0
    release_us: int = 0
    curve: str = DEFAULT_CURVE

    def level(self, now: int) -> float:
        elapsed = max(0, now - self.start_us)
        if elapsed < self.attack_us:
            # Fast initial rise, landing exactly on the target.
            t = elapsed / self.attack_us
            return self.initial + (self.target - self.initial) * (1 - (1 - t) ** 2)
        elapsed -= self.attack_us
        if elapsed >= self.release_us:
            return 0.0
        return self.target * _remaining(elapsed / self.release_us, self.curve)

    def trigger(self, now: int, drive: float, period_us: int, settings: Settings) -> None:
        """Retrigger from the current level, retaining the timing of an existing tail."""
        level = self.level(now)
        if drive <= level:
            return
        if now < self.start_us + self.attack_us:
            # A stronger input can raise the crest without postponing it.
            if drive > self.target:
                self.attack_us -= now - self.start_us
                self.start_us, self.initial, self.target = now, level, drive
            return
        self.start_us, self.initial, self.target = now, level, drive
        self.attack_us = round(period_us * settings.attack)
        self.release_us = round(period_us * settings.release)
        self.curve = settings.release_curve


@dataclass
class Band:
    envelope: Envelope = field(default_factory=Envelope)
    previous_transient: float = 0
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
        self.upcoming: list[int] = []
        self.previous_interval: int | None = None
        self.peak_until = 0
        self.strength = 0.0
        self.beats = 0
        self.onsets = 0
        self.last_beat: int | None = None

    def queue(self, frame: VisualizerFrame) -> None:
        # Roles arrive independently, often with a whole beat schedule before spectrum.
        if len(self.pending) + self.future_beats >= 16384:
            raise BufferError("Sendspin feature queue limit reached")
        if frame.is_downbeat is not None:
            heapq.heappush(self.upcoming, frame.timestamp_us)
        if frame.spectrum is not None or frame.peak_strength is not None:
            heapq.heappush(self.pending, (frame.timestamp_us, next(self.sequence), frame))

    @property
    def future_beats(self) -> int:
        return len(self.upcoming)

    def beat_interval(self, now: int) -> int:
        """Read the local tempo from the next scheduled beat, even during tempo changes."""
        if self.last_beat is not None:
            if self.upcoming:
                interval = self.upcoming[0] - self.last_beat
            else:
                interval = self.previous_interval
            if interval and 250_000 <= interval <= 1_500_000 and now - self.last_beat < interval:
                return interval
        return _DEFAULT_BEAT_US

    def clear_beats(self) -> None:
        """Drop the old schedule without dropping queued spectrum and onset frames."""
        self.upcoming.clear()
        self.beats = 0
        self.previous_interval = None
        self.last_beat = None

    def clear_from(self, timestamp_us: int) -> None:
        self.pending = [item for item in self.pending if item[0] < timestamp_us]
        heapq.heapify(self.pending)
        self.upcoming = [ts for ts in self.upcoming if ts < timestamp_us]
        heapq.heapify(self.upcoming)

    def _advance(self, now: int) -> int:
        while self.upcoming and self.upcoming[0] <= now:
            beat = heapq.heappop(self.upcoming)
            if self.last_beat is not None:
                self.previous_interval = beat - self.last_beat
            self.beats += 1
            self.last_beat = beat

        period_us = self.beat_interval(now)
        new_peak = 0.0
        while self.pending and self.pending[0][0] <= now:
            _, _, frame = heapq.heappop(self.pending)
            if frame.peak_strength is not None and frame.peak_strength >= 64:
                new_peak = max(new_peak, min(frame.peak_strength / 255, 1))
                self.onsets += 1
            if frame.spectrum is not None:
                values = [min(65535, max(0, x)) / 65535 for x in frame.spectrum]
                if len(values) == len(self.smoothed):
                    values = [a + (b - a) * 0.4 for a, b in zip(self.smoothed, values, strict=True)]
                self.smoothed = values
                self.energies = [math.sqrt(x) if x >= 0.05 else 0 for x in values]

        # Combine spectrum and onset ticks during attack. A long attack must not let
        # successive weaker hits extend the strongest onset indefinitely.
        if new_peak:
            self.strength = new_peak
            self.peak_until = now + round(period_us * self.settings.attack)
        elif now >= self.peak_until:
            self.strength = 0.0
        return period_us

    def render(self, now: int, lamps: dict[int, Lamp]) -> list[LightColor]:
        period_us = self._advance(now)
        n = len(lamps)
        usable = min(11, len(self.energies))
        # Smooth advances by 1/8 slot per beat. Use onsets if no beat grid is active.
        grid = self.last_beat is not None and self.future_beats > 0
        step = self.beats - 1 if grid else self.onsets
        position = step / 8 + now / 10_000_000
        result = []
        for index, (channel, lamp) in enumerate(sorted(lamps.items())):
            band = self.bands.setdefault(channel, Band())
            transient = 0.0
            if self.energies:
                lo = index * usable // n
                hi = max(lo + 1, (index + 1) * usable // n)
                bins = self.energies if n == 1 else self.energies[lo:hi]
                transient = band.transient(sum(bins) / len(bins))
            # Preserve the existing spectrum and onset weights and signed brightness range.
            drive = min(2.0, 1.25 * transient + 1.50 * self.strength)
            # A sustained or falling spectrum must not keep restarting the release.
            if self.strength or transient > band.previous_transient:
                band.envelope.trigger(now, drive, period_us, self.settings)
            band.previous_transient = transient
            pulse = band.envelope.level(now) - 1
            phase = (position + index / max(1, n - 1)) * math.pi / 2
            rgb = lamp.render(self.settings.variation, phase, pulse, self.settings.master)
            r, g, b = (int(max(0, min(v, 1)) * 65535) for v in rgb)
            result.append(LightColor(channel, r, g, b))
        return result
