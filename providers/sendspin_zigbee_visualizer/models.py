"""RGB frame format adapted from Music Assistant 2.11.1, Apache-2.0."""

from dataclasses import dataclass

from .lamp import _linear


@dataclass(frozen=True, slots=True)
class LightColor:
    channel_id: int
    red: int
    green: int
    blue: int


@dataclass(frozen=True, slots=True)
class Target:
    """Address of one physical lamp for this playback session."""

    channel_id: int
    ieee: str
    nwk: int
    endpoint: int
    entity: str


def to_xy(command: LightColor, *, vivid: bool = False) -> tuple[float, float, float]:
    """Convert 16-bit sRGB to CIE xy with a separate peak channel level."""
    rgb = (command.red, command.green, command.blue)
    level = max(rgb) / 65535
    if not level:
        return 0.3127, 0.3290, 0.0
    r, g, b = (_linear(value / 65535) for value in rgb)
    if vivid:
        # Gamut C primary weights for D65, as in the original streaming renderer.
        r, g, b = r * 0.286297145887, g * 0.316814021579, b * 0.396888832534
        total = r + g + b
        x = 0.692 * r + 0.170 * g + 0.153 * b
        y = 0.308 * r + 0.700 * g + 0.048 * b
    else:
        x = 0.4124 * r + 0.3576 * g + 0.1805 * b
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        total = x + y + 0.0193 * r + 0.1192 * g + 0.9505 * b
    return x / total, y / total, level
