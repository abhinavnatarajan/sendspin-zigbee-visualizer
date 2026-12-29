"""Lamp-relative colour motion in OKLCH, with independent output level."""

from __future__ import annotations

import math
from dataclasses import dataclass

type RGB = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class LampVariation:
    """Maximum excursions in degrees, L points, relative chroma %, and level points."""

    angle: int = 15
    lightness: int = 0
    chroma: int = 0
    brightness: int = 10


def _linear(value: float) -> float:
    """Decode sRGB to linear light."""
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _srgb(value: float) -> float:
    """Encode a linear channel for the streaming driver."""
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


# Matrices from Björn Ottosson, https://bottosson.github.io/posts/oklab/
def _oklch(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    """Convert an HA sRGB triplet to OKLab lightness, chroma and colour angle in radians."""
    r, g, b = (_linear(v / 255) for v in rgb)
    lms_l = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    lightness = 0.2104542553 * lms_l + 0.7936177850 * m - 0.0040720468 * s
    axis_a = 1.9779984951 * lms_l - 2.4285922050 * m + 0.4505937099 * s
    axis_b = 0.0259040371 * lms_l + 0.7827717662 * m - 0.8086757660 * s
    return lightness, math.hypot(axis_a, axis_b), math.atan2(axis_b, axis_a)


def _rgb(lightness: float, a: float, b: float) -> RGB:
    """Convert OKLab to unbounded linear sRGB."""
    lms_l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * lms_l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * lms_l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * lms_l - 0.7034186147 * m + 1.7076147010 * s,
    )


@dataclass(frozen=True, slots=True)
class Lamp:
    """One lamp's pre-stream OKLCH colour and Home Assistant brightness."""

    lightness: float = 1.0
    chroma: float = 0.0
    angle: float = 0.0
    level: float = 0.5

    @classmethod
    def capture(cls, rgb: tuple[int, int, int], brightness: int) -> Lamp:
        """Snapshot a light, keeping brightness separate from its reported colour."""
        return cls(*_oklch(rgb), brightness / 255)

    def render(self, variation: LampVariation, phase: float, pulse: float, master: float) -> RGB:
        """Apply colour motion and a signed audio pulse around the captured level."""
        if self.level == 0:
            return (0.0, 0.0, 0.0)
        level = master * min(1.0, max(0.0, self.level + pulse * variation.brightness / 100))
        if self.chroma < 1e-6:
            return (level, level, level)
        angle = self.angle + math.radians(variation.angle) * math.sin(phase)
        lightness = min(
            1.0, max(0.01, self.lightness + variation.lightness / 100 * math.cos(phase))
        )
        chroma = self.chroma * (1 + variation.chroma / 100 * math.sin(2 * phase))
        a, b = chroma * math.cos(angle), chroma * math.sin(angle)
        rgb = _rgb(lightness, a, b)
        # Reduce out-of-gamut chroma at constant colour angle instead of clipping channels.
        if min(rgb) < -1e-6:
            low, high = 0.0, 1.0
            for _ in range(12):
                mid = (low + high) / 2
                if min(_rgb(lightness, a * mid, b * mid)) < 0:
                    high = mid
                else:
                    low = mid
            rgb = _rgb(lightness, a * low, b * low)
        # The driver reads max(sRGB) as brightness. Scaling in linear space preserves xy.
        scale = _linear(level) / max(rgb)
        r, g, b_linear = rgb
        return _srgb(max(0, r) * scale), _srgb(max(0, g) * scale), _srgb(max(0, b_linear) * scale)
