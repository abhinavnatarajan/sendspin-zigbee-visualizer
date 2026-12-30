"""Validate Music Assistant settings and derive rendering parameters."""

from __future__ import annotations

import re
from dataclasses import dataclass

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
        (
            "Choose how far each lamp moves around the colour wheel. Set to 0 to keep its "
            "starting shade."
        ),
        15,
        180,
    ),
    Field(
        "lightness",
        "Lightness variation (± points)",
        (
            "Vary the tint between lighter and darker shades. Use Brightness variation to "
            "adjust the pulse."
        ),
        0,
        100,
    ),
    Field(
        "chroma",
        "Chroma variation (±%)",
        "Vary the intensity of the starting colour. Start with a colour to see the effect.",
        0,
        100,
    ),
    Field(
        "brightness",
        "Brightness variation (± points)",
        "At 40% brightness, 10 points of variation gives a range of 30–50% before master scaling.",
        10,
        100,
    ),
    Field(
        "master",
        "Master brightness (%)",
        (
            "Scale all brightness levels. At 50%, a pulse that ranges from 30% to 50% "
            "becomes 15% to 25%."
        ),
        100,
        100,
    ),
    Field(
        "attack_percent",
        "Attack (% of beat)",
        (
            "Choose how long a pulse takes to rise. At 120 BPM, 6% takes 30 ms. Set 0 for "
            "an instant rise."
        ),
        6,
        100,
    ),
    Field(
        "release_percent",
        "Release (% of beat)",
        (
            "Choose how long a pulse takes to fade. At 120 BPM, 80% takes 400 ms. Choose "
            "100% for one beat."
        ),
        80,
        200,
        1,
    ),
    Field(
        "latency_ms",
        "Light output lead (ms)",
        "Increase the lead if lights lag the speaker. Reduce it if lights react early or freeze.",
        20,
        3000,
    ),
)
LIMITS = {f.key: f for f in FIELDS}


RELEASE_CURVES = {
    "accelerating": "Accelerating exponential — slow start, fast finish",
    "exponential": "Exponential — fast start, long tail",
    "linear": "Linear — even fade",
    "two_stage": "Two-stage — quick dip, gentle tail",
    "smooth": "S-curve — gentle start and finish",
}
DEFAULT_CURVE = "accelerating"

type Values = dict[str, int | str | list[str]]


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
        if key == "release_curve":
            if not isinstance(value, str) or value not in RELEASE_CURVES:
                raise ValueError("Unknown release curve")
            continue
        field = LIMITS.get(key)
        if field is None or type(value) is not int or not field.min <= value <= field.max:
            raise ValueError("Unknown field or invalid integer range")
    return data


class Settings:
    def __init__(self, values: Values | None = None):
        self.values: Values = {f.key: f.default for f in FIELDS}
        self.values["lights"] = []
        self.values["release_curve"] = DEFAULT_CURVE
        self.apply({} if values is None else values)

    def apply(self, changes: Values) -> None:
        values = self.values | _validate(changes)
        self.values = values
        self.lights = tuple(values["lights"])
        self.variation = LampVariation(
            **{k: values[k] for k in ("angle", "lightness", "chroma", "brightness")}
        )
        self.attack = values["attack_percent"] / 100
        self.release = values["release_percent"] / 100
        self.release_curve = values["release_curve"]
        self.master = values["master"] / 100
        self.lead = values["latency_ms"] * 1000
